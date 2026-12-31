"""Submit supported verified Greenhouse forms using the saved candidate profile.

Run without --live for a read-only preview. Uncertain submissions are never retried.
"""
import argparse
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from playwright.sync_api import sync_playwright
from backend.app.core.database import SessionLocal
from backend.app.matching.profile import load_candidate_profile
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.models.models import Job, JobApplication
from backend.app.services.personal_preparation import job_score, suitable
from backend.app.services.agent_settings import load_settings

HOSTS = {'boards.greenhouse.io', 'job-boards.greenhouse.io'}
CONFIRMATIONS = ('your application has been submitted', 'application submitted',
                 'thank you for applying', 'thanks for applying')
log = logging.getLogger('careerradar.auto_apply')


def supported_url(value):
    try:
        u = urlsplit(value or '')
        return (u.scheme == 'https' and u.hostname in HOSTS and u.port in (None, 443)
                and not u.username and not u.password
                and bool(re.fullmatch(r'/[A-Za-z0-9_-]+/jobs/[0-9]+/?', u.path)))
    except ValueError:
        return False


def resume_file(profile):
    for name in profile.get('resume_paths') or []:
        p = Path(name)
        if p.is_file() and p.suffix.lower() == '.pdf':
            return p.resolve()
    return None


def already_applied(db, job, url):
    application = db.scalar(select(JobApplication.id).where(
        JobApplication.status.in_(['APPLIED', 'ASSESSMENT', 'INTERVIEW', 'OFFER', 'REJECTED', 'SUBMITTING', 'SUBMISSION_UNKNOWN']),
        (JobApplication.record_id == job.record_id) | (JobApplication.application_url == url) |
        ((JobApplication.company_id == job.company_id) &
         (func.lower(JobApplication.job_title) == job.job_title.lower()))
    ).limit(1))
    prior_attempt = db.scalar(select(ApplicationPreparation.id).join(Job, Job.record_id == ApplicationPreparation.job_id).where(
        ApplicationPreparation.status.in_(['SUBMITTING', 'SUBMISSION_UNKNOWN', 'SUBMITTED']),
        (Job.record_id == job.record_id) | (Job.application_url == url) |
        ((Job.company_id == job.company_id) & (func.lower(Job.job_title) == job.job_title.lower()))
    ).limit(1))
    return application is not None or prior_attempt is not None


def confirmation(text):
    text = ' '.join(text.lower().split())
    return next((phrase for phrase in CONFIRMATIONS if phrase in text), None)


def fill_form(page, url, job, profile, resume):
    """Return a submit locator only after checking the hosted form and required fields."""
    page.goto(url, wait_until='domcontentloaded', timeout=45000)
    if not supported_url(page.url) or urlsplit(page.url).path.rstrip('/') != urlsplit(url).path.rstrip('/'):
        raise ValueError('Application page redirected')
    if job.job_title.casefold() not in ' '.join(page.locator('body').inner_text().split()).casefold():
        raise ValueError('Job title could not be confirmed')
    if page.locator('iframe[src*="captcha"], .g-recaptcha, [data-sitekey]').count():
        raise ValueError('CAPTCHA or verification required')
    form = page.locator('form').filter(has=page.locator('#email')).filter(has=page.locator('#first_name'))
    if form.count() != 1:
        raise ValueError('Supported application form not found')
    action = form.evaluate('(f) => ({action: f.action, method: f.method})')
    destination = urlsplit(action['action'])
    if (action['method'].lower() != 'post' or destination.scheme != 'https'
            or destination.hostname != urlsplit(url).hostname or destination.port not in (None, 443)):
        raise ValueError('Unexpected form destination')
    names = (profile.get('full_name') or '').strip().split()
    if len(names) < 2 or not profile.get('email') or not profile.get('phone') or not resume:
        raise ValueError('Candidate contact details or resume missing')
    fields = {'#first_name': names[0], '#last_name': ' '.join(names[1:]),
              '#email': profile['email'], '#phone': profile['phone']}
    for selector, value in fields.items():
        field = form.locator(selector)
        if field.count() != 1 or not field.is_visible():
            raise ValueError('Supported contact fields not found')
        field.fill(str(value))
    upload = form.locator('input[type=file][name="resume"], input[type=file]#resume')
    if upload.count() != 1:
        raise ValueError('Resume upload field not found')
    upload.set_input_files(str(resume))
    # Never guess answers to employer-specific questions or accept consent boxes.
    valid = form.evaluate('''(f) => Array.from(f.elements).every(e => {
      if (e.disabled || e.type === 'hidden') return true;
      if (e.required && !e.checkValidity()) return false;
      if (e.getAttribute('aria-required') === 'true' && !e.value) return false;
      if (e.required && (e.type === 'checkbox' || e.type === 'radio')) return false;
      return true;
    })''')
    if not valid:
        raise ValueError('Employer questions or consent require review')
    button = form.locator('#submit_app, button[type="submit"], input[type="submit"]')
    if button.count() != 1 or not button.is_visible() or not button.is_enabled():
        raise ValueError('Submit button not available')
    return button


def run(live=False):
    if live and not load_settings().auto_apply_enabled:
        log.info('Automatic applications are disabled in settings')
        return
    profile = load_candidate_profile()
    resume = resume_file(profile)
    with SessionLocal() as db:
        rows = db.execute(select(ApplicationPreparation, Job).join(Job, Job.record_id == ApplicationPreparation.job_id)
            .where(ApplicationPreparation.status.in_(['READY_FOR_REVIEW', 'APPROVED'])).order_by(ApplicationPreparation.prepared_at)).all()
        eligible = []
        for prep, job in rows:
            score = job_score(db, job, profile)
            url = score.get('application_url')
            if (not prep.missing and not job.is_expired and not job.is_duplicate and suitable(score)
                    and supported_url(url) and not already_applied(db, job, url)):
                eligible.append((prep, job, url))
        if not live:
            print('Supported eligible applications:', len(eligible))
            return
        if not eligible:
            log.info('No supported eligible applications')
            return
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                for prep, job, url in eligible:
                    if not load_settings().auto_apply_enabled:
                        log.info('Automatic applications disabled; stopping')
                        break
                    if already_applied(db, job, url):
                        continue
                    context = browser.new_context()
                    host = urlsplit(url).hostname
                    posted = [False]
                    allow_post = [False]
                    def guard(route):
                        req = route.request
                        dest = urlsplit(req.url)
                        if (req.method != 'GET' and not allow_post[0]) or ((req.method != 'GET' or req.is_navigation_request()) and (dest.scheme != 'https' or dest.hostname != host)):
                            route.abort()
                        else:
                            if req.method == 'POST' and dest.hostname == host:
                                posted[0] = True
                            route.continue_()
                    context.route('**/*', guard)
                    page = context.new_page()
                    claimed = False
                    try:
                        button = fill_form(page, url, job, profile, resume)
                        if not load_settings().auto_apply_enabled:
                            log.info('Automatic applications disabled before submission')
                            break
                        claim = db.execute(update(ApplicationPreparation).where(ApplicationPreparation.id == prep.id,
                            ApplicationPreparation.status.in_(['READY_FOR_REVIEW', 'APPROVED'])).values(status='SUBMITTING'))
                        db.commit()
                        if not claim.rowcount:
                            continue
                        claimed = True
                        if confirmation(page.locator('body').inner_text()):
                            raise ValueError('Confirmation already present before submission')
                        posted[0] = False
                        allow_post[0] = True
                        button.click(timeout=15000)
                        page.wait_for_function("""() => /your application has been submitted|application submitted|thank you for applying|thanks for applying/i.test(document.body.innerText)""", timeout=20000)
                        evidence = confirmation(page.locator('body').inner_text())
                        if not evidence or not posted[0]:
                            raise ValueError('Confirmation not found')
                        prep.status = 'SUBMITTED'
                        db.add(JobApplication(application_key='careerradar:' + job.record_id, record_id=job.record_id,
                            company_id=job.company_id, company_name=job.company.name, job_title=job.job_title,
                            city=job.location, application_url=url, status='APPLIED', applied_at=datetime.now(timezone.utc),
                            notes='Greenhouse confirmation: ' + evidence))
                        db.commit()
                        log.info('Submission confirmed for preparation %s', prep.id)
                    except Exception as exc:
                        db.rollback()
                        row = db.get(ApplicationPreparation, prep.id)
                        if row and claimed:
                            row.status = 'SUBMISSION_UNKNOWN'
                        elif row and row.status in ('READY_FOR_REVIEW', 'APPROVED'):
                            row.status = 'NEEDS_REVIEW'
                            row.missing = [*(row.missing or []), str(exc) if isinstance(exc, ValueError) else 'Application form requires review']
                        db.commit()
                        log.warning('Preparation %s requires review (%s)', prep.id, type(exc).__name__)
                    finally:
                        context.close()
            finally:
                browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Submit supported applications')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    os.chdir(root)
    (root / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, handlers=[RotatingFileHandler(root / 'logs' / 'auto_apply.log', maxBytes=1000000, backupCount=3, encoding='utf-8')])
    run(args.live)


if __name__ == '__main__':
    main()

"""Six-sheet Excel reports built from stored CareerRadar records."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo
import os

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter
from sqlalchemy import inspect, select
from sqlalchemy.orm import selectinload

from backend.app.models.models import Job, JobApplication, CompanySource, VerificationHistory
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.models.personal_report import PersonalReport
from backend.app.matching.personal_scoring import score_job
from backend.app.matching.profile import load_candidate_profile
from backend.app.matching.posting_dates import get_posted_date

IST = ZoneInfo('Asia/Kolkata')
ROOT = Path(__file__).resolve().parents[3]


def reports_directory():
    path = Path(os.getenv('PERSONAL_REPORTS_DIR', str(ROOT / 'data' / 'reports'))).expanduser()
    return path.resolve()


def aware(value):
    if value is None: return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def excel_time(value):
    return aware(value).astimezone(IST).replace(tzinfo=None) if value else None


def safe_url(value):
    try:
        parsed = urlsplit(value or '')
        return value if parsed.scheme in ('http', 'https') and parsed.hostname else None
    except ValueError:
        return None


def append_row(sheet, values):
    sheet.append([ILLEGAL_CHARACTERS_RE.sub('', v)[:32767] if isinstance(v, str) else v for v in values])
    for cell in sheet[sheet.max_row]:
        # Treat all imported text as text, including values beginning with '='.
        if isinstance(cell.value, str):
            cell.data_type = 's'
        if isinstance(cell.value, datetime):
            cell.number_format = 'yyyy-mm-dd hh:mm'


def link_cell(sheet, column, value):
    url = safe_url(value)
    if url:
        cell = sheet.cell(sheet.max_row, column)
        cell.value = url
        cell.data_type = 's'
        cell.hyperlink = url
        cell.style = 'Hyperlink'


def style_sheet(sheet):
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='17365D')
        cell.font = Font(name='Calibri', bold=True, color='FFFFFF')
        cell.alignment = Alignment(vertical='center', wrap_text=True)
    sheet.row_dimensions[1].height = 32
    for column in sheet.columns:
        width = max((len(str(c.value or '')) for c in column), default=10)
        sheet.column_dimensions[get_column_letter(column[0].column)].width = min(55, max(13, width + 2))


def build_workbook(db, generated_at, cutoff):
    profile = load_candidate_profile()
    jobs = db.scalars(select(Job).options(selectinload(Job.company), selectinload(Job.skills))).all()
    histories = db.scalars(select(VerificationHistory).where(VerificationHistory.target_type == 'JOB')
                           .order_by(VerificationHistory.checked_at.desc())).all()
    latest = {}
    for h in histories:
        latest.setdefault(h.target_id, h)
    preps = {p.job_id: p for p in db.scalars(select(ApplicationPreparation)).all()}
    apps = db.scalars(select(JobApplication)).all()
    source_table_available = inspect(db.connection()).has_table('company_sources')
    sources = db.scalars(select(CompanySource)).all() if source_table_available else []
    wb = Workbook()
    summary = wb.active
    summary.title = 'Executive Summary'
    recommended = wb.create_sheet('Recommended Jobs')
    new = wb.create_sheet('Newly Discovered Jobs')
    tracker = wb.create_sheet('Application Tracker')
    filtered = wb.create_sheet('Rejected or Filtered Jobs')
    health = wb.create_sheet('Source Health')
    append_row(summary, ['Metric', 'Value', 'Location', 'Jobs', 'Category', 'Jobs', 'Source', 'Jobs'])
    append_row(recommended, ['S.No', 'Job Title', 'Company', 'Location', 'Experience (months min)', 'Salary',
        'Employment Type', 'Match Score', 'Match Category', 'Required Skills', 'Posting Date', 'Verification Date',
        'Source', 'Direct Job URL', 'Application URL', 'Eligibility', 'Recommendation', 'Application Status'])
    append_row(new, ['Job Title', 'Company', 'Source', 'First Discovered (IST)', 'Verification Status', 'Application URL'])
    append_row(tracker, ['Job Title', 'Company', 'Location', 'Date Discovered', 'Date Prepared', 'Date Approved',
        'Actual Application Date', 'Current Status', 'Resume Version', 'Confirmation Evidence', 'Follow-up Date', 'Notes'])
    append_row(filtered, ['Job Title', 'Company', 'Source', 'Reason Rejected', 'Experience Mismatch', 'Location Mismatch',
        'Unpaid Internship', 'Suspicious Listing', 'Expired Listing', 'Duplicate Listing'])
    append_row(health, ['Source Name', 'Last Successful Collection', 'Jobs Collected', 'Error Status', 'Error Details', 'Next Scheduled Collection'])
    locations, categories, source_counts = Counter(), Counter(), Counter()
    recs, new_count, verified_count = [], 0, 0
    for job in jobs:
        h = latest.get(job.record_id)
        verified = bool(h and h.verification_status == 'VERIFIED' and h.application_availability == 'DIRECT_APPLICATION_OPEN'
                        and not job.is_expired and not job.is_duplicate)
        if verified: verified_count += 1
        url = h.resolved_application_url if verified else job.application_url
        skills = [s.skill_name for s in job.skills] or job.technologies or []
        score = score_job({'title': job.job_title, 'skills': skills, 'eligibility': job.candidate_eligibility,
            'expired': job.is_expired, 'duplicate': job.is_duplicate, 'description': job.description,
            'application_url': url, 'location': job.location, 'experience_min_months': job.experience_min_months,
            'salary': job.salary_text, 'posted_date': get_posted_date(job.record_id), 'graduation_years': job.graduation_years, 'verified': verified}, profile)
        source = job.source_type or 'Unknown'
        locations[job.location or 'Unknown'] += 1
        categories[score['category']] += 1
        source_counts[source] += 1
        if not job.is_duplicate and aware(job.first_discovered_at) and (cutoff is None or aware(job.first_discovered_at) > aware(cutoff)) and aware(job.first_discovered_at) <= aware(generated_at):
            new_count += 1
            append_row(new, [job.job_title, job.company.name, source, excel_time(job.first_discovered_at),
                             h.verification_status if h else 'UNVERIFIED', url])
            link_cell(new, 6, url)
        if verified and score['eligibility'] == 'ELIGIBLE' and score['category'] in ('High Match', 'Possible Match'):
            recs.append((job, score, h, url, source, skills))
        else:
            flags = score['flags']
            reason = ', '.join(flags) or ('Verification required' if not verified else 'Eligibility or score requires review')
            append_row(filtered, [job.job_title, job.company.name, source, reason, 'Experience exceeds profile' in flags,
                score['points']['location'] == 0, 'Unpaid internship' in flags,
                any('Suspicious' in f or 'fee' in f for f in flags), bool(job.is_expired), bool(job.is_duplicate)])
    for number, (job, score, h, url, source, skills) in enumerate(sorted(recs, key=lambda r: r[1]['total'], reverse=True), 1):
        prep = preps.get(job.record_id)
        app = next((a for a in apps if a.record_id == job.record_id), None)
        append_row(recommended, [number, job.job_title, job.company.name, job.location, job.experience_min_months,
            job.salary_text, job.employment_type, score['total'], score['category'], ', '.join(skills), get_posted_date(job.record_id),
            excel_time(h.checked_at), source, job.source_url, url, job.candidate_eligibility,
            'Review application', app.status if app else prep.status if prep else 'Recommended'])
        link_cell(recommended, 14, job.source_url)
        link_cell(recommended, 15, url)
    jobs_by_id = {j.record_id: j for j in jobs}
    tracked_ids = set()
    for app in apps:
        job = jobs_by_id.get(app.record_id)
        prep = preps.get(app.record_id)
        if app.record_id: tracked_ids.add(app.record_id)
        # Existing tracker has no dedicated submission evidence field.
        confirmed = bool(app.status == 'APPLIED' and (app.notes or '').startswith('Greenhouse confirmation:'))
        status = 'APPLIED (confirmed)' if confirmed else 'APPLIED (unconfirmed)' if app.status == 'APPLIED' else app.status
        append_row(tracker, [app.job_title, app.company_name, app.city, excel_time(job.first_discovered_at) if job else None,
            excel_time(prep.prepared_at) if prep else None, excel_time(prep.approved_at) if prep else None,
            excel_time(app.applied_at) if confirmed else None, status, f'Draft #{prep.id}' if prep else None, app.notes if confirmed else None, None, app.notes])
    for job_id, prep in preps.items():
        job = jobs_by_id.get(job_id)
        if job and job_id not in tracked_ids:
            append_row(tracker, [job.job_title, job.company.name, job.location, excel_time(job.first_discovered_at),
                excel_time(prep.prepared_at), excel_time(prep.approved_at), None, prep.status, f'Draft #{prep.id}', None, None, None])
    if not source_table_available:
        append_row(health, ['Company sources', None, None, 'UNAVAILABLE', 'Source table is not present', None])
    grouped = defaultdict(list)
    for source in sources:
        grouped[source.ats_platform or source.source_type or 'Unknown'].append(source)
    for name, group in sorted(grouped.items()):
        success = [aware(s.last_successful_scan) for s in group if s.last_successful_scan]
        next_runs = [aware(s.next_scheduled_scan) for s in group if s.next_scheduled_scan]
        failed = [s for s in group if s.failure_reason]
        append_row(health, [name, excel_time(max(success)) if success else None,
            sum(s.last_discovered_job_count or 0 for s in group), 'Failures' if failed else 'No recorded failures',
            f'{len(failed)} source(s) reported errors' if failed else None, excel_time(min(next_runs)) if next_runs else None])
    from backend.app.scraper.personal_discovery import configured_portals
    for adapter in configured_portals():
        append_row(health, [adapter.name, None, None, adapter.health(),
                            'No collection history recorded for this adapter', None])
    from backend.app.services.smart_search import state_db
    from backend.app.services.company_outreach import list_drafts
    with state_db() as state:
        new_companies = state.execute('SELECT count(*) FROM companies WHERE found_at >= ?',
            ((aware(generated_at) - timedelta(days=1)).isoformat(),)).fetchone()[0]
    followups_due = sum(bool(d.get('follow_body') and not d.get('follow_sent_at') and d['status'] == 'SENT') for d in list_drafts())
    metrics = [('Report generated (IST)', excel_time(generated_at)), ('New companies in 24h', new_companies),
        ('Follow-ups due', followups_due), ('Applications needing review', sum(a.status in ('SUBMITTING', 'SUBMISSION_UNKNOWN') for a in apps)),
        ('Offers', sum(a.status == 'OFFER' for a in apps)), ('Total jobs discovered', len(jobs)),
        ('Newly discovered', new_count), ('Active verified jobs', verified_count), ('High Match', categories['High Match']),
        ('Possible Match', categories['Possible Match']), ('Low Match', categories['Low Match']),
        ('Applications prepared today', sum(excel_time(p.prepared_at).date() == excel_time(generated_at).date() for p in preps.values())),
        ('Awaiting review', sum(p.status == 'READY_FOR_REVIEW' for p in preps.values())),
        ('Approved', sum(p.status == 'APPROVED' for p in preps.values())),
        ('Confirmed submissions', sum(a.status == 'APPLIED' and (a.notes or '').startswith('Greenhouse confirmation:') for a in apps)), ('User-recorded applied, unverified', sum(a.status == 'APPLIED' and not (a.notes or '').startswith('Greenhouse confirmation:') for a in apps)),
        ('Assessments', sum(a.status == 'ASSESSMENT' for a in apps)), ('Interviews', sum(a.status == 'INTERVIEW' for a in apps))]
    for i in range(max(len(metrics), len(locations), len(categories), len(source_counts))):
        metric = metrics[i] if i < len(metrics) else (None, None)
        loc = list(locations.items())[i] if i < len(locations) else (None, None)
        cat = list(categories.items())[i] if i < len(categories) else (None, None)
        src = list(source_counts.items())[i] if i < len(source_counts) else (None, None)
        append_row(summary, [*metric, *loc, *cat, *src])
    for sheet in wb:
        style_sheet(sheet)
    if recommended.max_row > 1:
        recommended.conditional_formatting.add(f'H2:H{recommended.max_row}', ColorScaleRule(
            start_type='num', start_value=0, start_color='F8696B', mid_type='num', mid_value=65,
            mid_color='FFEB84', end_type='num', end_value=100, end_color='63BE7B'))
    if locations:
        chart = BarChart()
        chart.title = 'Jobs by location'
        chart.add_data(Reference(summary, min_col=4, min_row=1, max_row=len(locations)+1), titles_from_data=True)
        chart.set_categories(Reference(summary, min_col=3, min_row=2, max_row=len(locations)+1))
        summary.add_chart(chart, 'J2')
    return wb


def generate_report(db, period='Manual', now=None):
    if period not in ('Morning', 'Evening', 'Manual'):
        raise ValueError('Invalid report period')
    now = aware(now or datetime.now(timezone.utc))
    previous = db.scalar(select(PersonalReport).order_by(PersonalReport.cutoff_at.desc()).limit(1))
    workbook = build_workbook(db, now, previous.cutoff_at if previous else None)
    directory = reports_directory()
    directory.mkdir(parents=True, exist_ok=True)
    date = now.astimezone(IST).date().isoformat()
    filename = f'Personal_Job_Report_{date}_{period}.xlsx'
    if (directory / filename).exists():
        filename = f'Personal_Job_Report_{date}_{period}_{uuid4().hex[:8]}.xlsx'
    path = directory / filename
    with path.open('xb') as stream:
        workbook.save(stream)
    row = PersonalReport(period=period, filename=filename, generated_at=now, cutoff_at=now)
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return row

import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {title:"CareerRadar | Developer job dashboard",description:"Your daily developer opportunities and application tracker"};
export default function Layout({children}:{children:React.ReactNode}) {
  return <html lang="en"><body>{children}</body></html>;
}


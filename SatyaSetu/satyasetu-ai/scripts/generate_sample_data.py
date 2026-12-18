"""Generate realistic sample enterprise PDFs + a matching RAG evaluation dataset.

Creates:
    data/raw_pdfs/HR_Compliance_Policy.pdf   (7 pages)
    data/raw_pdfs/FinTech_Security_SOP.pdf   (7 pages)
    data/eval_dataset.json                   (15 Q&A pairs with ground truth + source page)

All content is for a FICTIONAL company ("Navyuga FinServe Pvt. Ltd.") and exists only
to demo SatyaSetu AI. Run from anywhere:

    python scripts/generate_sample_data.py [--force]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

from fpdf import FPDF
from fpdf.enums import XPos, YPos

ROOT = Path(__file__).resolve().parent.parent
PDF_DIR = ROOT / "data" / "raw_pdfs"
EVAL_PATH = ROOT / "data" / "eval_dataset.json"

COMPANY = "Navyuga FinServe Pvt. Ltd."

# A section = (key, title, [blocks]); a block starting with "- " is a bullet,
# a block starting with "## " is a sub-heading, anything else is a paragraph.
Section = Tuple[str, str, List[str]]

HR_SECTIONS: List[Section] = [
    ("hr_intro", "1. Purpose, Scope and Document Control", [
        f"This Human Resources Compliance Policy (the \"Policy\") sets out the employment standards, "
        f"entitlements and behavioural expectations that apply to every employee of {COMPANY} "
        "(\"Navyuga\" or the \"Company\"). It consolidates the earlier Leave Manual, Code of Conduct and "
        "Benefits Handbook into a single controlled document.",
        "## Scope",
        "- Applies to all full-time employees, fixed-term contract staff and interns across all Navyuga offices in India.",
        "- Consultants and vendor staff must follow Sections 4 (Code of Conduct) and 5 (Whistleblower and Anti-Bribery) while on Company premises or systems.",
        "- Where local law provides a more generous entitlement, the local law prevails.",
        "## Document Control",
        "- Policy ID: NFS-HR-POL-001. Version: 3.2.",
        "- Effective date: 1 April 2025. Next scheduled review: 31 March 2026.",
        "- Policy owner: Chief Human Resources Officer (CHRO). Approved by: Board Nomination and Remuneration Committee.",
        "- Any exception to this Policy must be approved in writing by the CHRO and recorded in the HR exceptions register.",
        "## Definitions",
        "Working day means Monday to Friday excluding declared public holidays. Reporting manager means the "
        "people manager recorded against the employee in the HRMS (Navyuga PeopleHub). CTC means annual "
        "cost to company as stated in the offer letter.",
    ]),
    ("hr_hours", "2. Working Hours, Attendance and Hybrid Work", [
        "The standard working day is 9 hours, including a 1-hour meal break, for a total of 40 productive hours per week. "
        "Core collaboration hours are 10:30 AM to 4:30 PM IST, during which all employees are expected to be available. "
        "Outside core hours, employees may flex their start and end times with the agreement of their reporting manager.",
        "## Hybrid Work Model",
        "- Employees in hybrid roles must work from their assigned Navyuga office a minimum of 3 days per week.",
        "- Tuesdays and Thursdays are designated anchor days on which all team members are expected in the office.",
        "- Employees may work remotely from outside their home city for up to 15 working days per calendar year, subject to prior approval from their reporting manager in PeopleHub.",
        "- Working from outside India requires CHRO and CISO approval because of data-protection and tax implications.",
        "## Attendance",
        "Attendance is recorded through badge swipes and the PeopleHub check-in. Three or more unexplained "
        "absences in a calendar month will be referred to the HR Business Partner. Overtime for eligible "
        "(non-managerial) roles is compensated at twice the hourly rate or as compensatory off within 30 days.",
    ]),
    ("hr_leave", "3. Leave Policy", [
        "Navyuga provides the following leave entitlements per calendar year. Leave must be applied for in PeopleHub "
        "and approved by the reporting manager before it is availed, except in emergencies.",
        "## Earned (Annual) Leave",
        "- Full-time employees are entitled to 24 days of paid earned leave per calendar year, accruing at 2 days per completed month of service.",
        "- Unused earned leave may be carried forward up to a maximum accumulated balance of 30 days; any excess lapses on 31 December.",
        "- At separation, up to 15 days of accumulated earned leave are encashed at the basic salary rate.",
        "## Sick and Casual Leave",
        "- 12 days of paid sick leave per year. A medical certificate is mandatory for sick leave exceeding 2 consecutive days.",
        "- 7 days of casual leave per year, which cannot be carried forward or encashed.",
        "## Parental and Other Leave",
        "- Maternity leave: 26 weeks of fully paid leave for the first two children, in line with the Maternity Benefit Act.",
        "- Paternity leave: 15 working days of paid leave, to be availed within 6 months of the child's birth or adoption.",
        "- Bereavement leave: 5 working days on the death of an immediate family member.",
        "- Public holidays: 10 fixed public holidays plus 2 floating holidays of the employee's choice from the published list.",
        "Leave without pay beyond 30 consecutive days requires CHRO approval.",
    ]),
    ("hr_conduct", "4. Code of Conduct and Prevention of Sexual Harassment (POSH)", [
        "All employees must act with integrity, treat colleagues with dignity and protect Company and customer information. "
        "Discrimination on the basis of gender, religion, caste, disability, age, sexual orientation or any other protected "
        "characteristic is strictly prohibited.",
        "## Gifts and Hospitality",
        "- Employees may accept gifts or hospitality from business partners only up to a value of INR 5,000 per occasion.",
        "- Any gift above INR 5,000 must be declared to Compliance within 7 days and is handed over to the Company.",
        "- Cash or cash-equivalent gifts (vouchers, gift cards) may never be accepted, regardless of value.",
        "## Conflict of Interest",
        "Every employee must submit an annual Conflict of Interest declaration in PeopleHub by 31 January each year, "
        "and immediately whenever a new potential conflict arises (for example, a relative joining a vendor).",
        "## Prevention of Sexual Harassment (POSH)",
        "- Navyuga has an Internal Complaints Committee (ICC) of 4 members, presided over by a senior woman employee and including one external member from an NGO.",
        "- A complaint should be filed with the ICC within 3 months of the incident (extendable by a further 3 months for valid reasons).",
        "- The ICC completes its inquiry within 90 days of receiving the complaint, and the Company acts on its recommendations within 60 days.",
        "- All employees must complete POSH awareness training within 30 days of joining and annually thereafter.",
    ]),
    ("hr_whistle", "5. Whistleblower and Anti-Bribery Policy", [
        "Navyuga encourages employees, vendors and customers to report suspected fraud, bribery, data misuse or "
        "violations of law or Company policy without fear of retaliation.",
        "## How to Report",
        "- Email the Ethics Office at ethics@navyuga-finserve.example or call the 24x7 Ethics Hotline at 1800-200-4455 (toll free).",
        "- Reports may be made anonymously. The Ethics Office acknowledges every report within 48 hours.",
        "- Investigations are completed within 60 days; complex cases may be extended once with Audit Committee approval.",
        "- Concerns involving a director or the CEO may be escalated directly to the Chairperson of the Audit Committee.",
        "## Non-Retaliation",
        "Any form of retaliation against a whistleblower acting in good faith is a disciplinary offence that may lead "
        "to termination. Knowingly false reports made with malicious intent are also subject to disciplinary action.",
        "## Anti-Bribery and Anti-Corruption",
        "Employees must never offer, promise, give or accept any bribe, kickback or facilitation payment, directly or through "
        "third parties. Interactions with government officials involving any payment or hospitality require prior written "
        "approval from the Chief Compliance Officer. Violations are reported to the Audit Committee every quarter.",
    ]),
    ("hr_benefits", "6. Compensation, Benefits and Expenses", [
        "## Insurance and Wellbeing",
        "- Group health insurance: family floater cover of INR 5,00,000 per year covering employee, spouse and up to two children; parents may be added at the employee's cost.",
        "- Group term life insurance: cover of 3 times annual CTC.",
        "- Employee Assistance Programme: free and confidential counselling, up to 6 sessions per year.",
        "## Learning and Development",
        "Each employee has an annual Learning and Development budget of INR 50,000 for approved certifications, courses "
        "and conferences. Employees who receive more than INR 1,00,000 of sponsored learning in a year must sign a 12-month "
        "service agreement.",
        "## Expense Reimbursement",
        "- Expense claims must be submitted in PeopleHub with original receipts within 30 days of the expense; claims after 30 days require CFO approval.",
        "- Domestic air travel is economy class for all grades; business class is permitted only for international flights longer than 6 hours for Vice President grade and above.",
        "- Hotel stay is capped at INR 8,000 per night in metro cities and INR 5,000 per night in other cities.",
        "## Probation and Notice Period",
        "- New employees serve a probation period of 6 months, during which the notice period is 15 days.",
        "- After confirmation, the notice period is 60 days for all employees and 90 days for employees at Manager grade and above.",
    ]),
    ("hr_discipline", "7. Mandatory Training, Disciplinary Process and Policy Breaches", [
        "## Mandatory Compliance Training",
        "All employees must complete the following e-learning modules within 30 days of joining and every year thereafter: "
        "Code of Conduct, POSH, Information Security Awareness, Anti-Money Laundering (AML) basics and Data Privacy. "
        "If annual training is not completed by the due date, a 15-day grace period applies, after which the employee's "
        "system access is suspended until completion.",
        "## Disciplinary Process",
        "- Step 1: Verbal warning by the reporting manager, recorded in PeopleHub.",
        "- Step 2: Written warning issued by HR, valid for 12 months.",
        "- Step 3: Final written warning and/or suspension pending inquiry.",
        "- Step 4: Termination of employment, approved by the CHRO.",
        "Serious misconduct, including fraud, bribery, harassment, theft or wilful data leakage, may lead to immediate "
        "suspension and termination without following the progressive steps. The employee always has the right to be heard "
        "and to appeal to the CHRO within 7 days of a disciplinary decision.",
        "## Record Keeping",
        "HR records, including disciplinary files, are retained for 8 years after an employee's separation and then securely destroyed.",
    ]),
]

SEC_SECTIONS: List[Section] = [
    ("sec_intro", "1. Purpose, Scope and Regulatory Alignment", [
        f"This Information Security Standard Operating Procedure (SOP) defines the mandatory security controls for "
        f"{COMPANY}'s digital lending, UPI payments and prepaid wallet platforms. It is aligned with the RBI Master "
        "Direction on IT Governance, Risk, Controls and Assurance Practices, the CERT-In Directions of 2022, PCI DSS v4.0 "
        "and the Digital Personal Data Protection Act, 2023.",
        "## Document Control",
        "- SOP ID: NFS-SEC-SOP-007. Version: 2.4. Effective date: 1 January 2025.",
        "- SOP owner: Chief Information Security Officer (CISO). Reviewed annually by the IT Strategy Committee of the Board.",
        "- Applies to all employees, contractors, vendors and systems that store, process or transmit Navyuga or customer data.",
        "## Roles",
        "- CISO: owns this SOP, the security operations centre (SOC) and incident response.",
        "- Data owners (business heads): classify data and approve access.",
        "- System owners: implement controls and remediate audit findings within agreed timelines.",
        "Non-compliance with this SOP is treated as a disciplinary matter under the HR Compliance Policy.",
    ]),
    ("sec_data", "2. Data Classification and Encryption", [
        "All information assets are classified into four levels: Public, Internal, Confidential and Restricted. "
        "Customer KYC documents, Aadhaar and PAN details, card data and authentication secrets are classified as Restricted.",
        "## Encryption Standards",
        "- Data at rest: Restricted and Confidential data must be encrypted using AES-256.",
        "- Data in transit: TLS 1.2 or higher is mandatory for all connections; TLS 1.3 is preferred for new services. SSL and TLS 1.0/1.1 are prohibited.",
        "- Cryptographic keys are generated and stored in a FIPS 140-2 Level 3 Hardware Security Module (HSM) and are rotated at least every 12 months.",
        "## Card and Identity Data Handling",
        "- Full card numbers (PAN) must never be stored after authorisation unless tokenised; when displayed, PAN is masked to show only the first 6 and last 4 digits.",
        "- CVV and PIN data must never be stored in any form.",
        "- Aadhaar numbers are stored only in the Aadhaar Data Vault and are referenced elsewhere by a reference key.",
        "## Data Localisation",
        "All payment system data is stored only in data centres located in India, as required by the RBI directive on "
        "storage of payment system data.",
    ]),
    ("sec_access", "3. Identity and Access Management", [
        "Access is granted on the principle of least privilege and need-to-know, and requires approval by the data owner.",
        "## Authentication",
        "- Multi-factor authentication (MFA) is mandatory for all remote access, email, cloud consoles and every privileged account.",
        "- Passwords must be at least 14 characters long. Privileged account passwords are rotated every 90 days; standard user passwords do not expire unless compromise is suspected.",
        "- Accounts are locked after 5 consecutive failed login attempts.",
        "## Privileged Access",
        "- All privileged (admin, root, DBA) access is brokered through the Privileged Access Management (PAM) vault with full session recording.",
        "- Production database access requires a valid change or incident ticket and is time-bound to a maximum of 4 hours.",
        "## Joiners, Movers and Leavers",
        "- User access reviews are performed quarterly by data owners; privileged access is reviewed monthly.",
        "- Access of separated employees must be revoked within 24 hours of the last working day (immediately for terminations for cause).",
        "- Accounts inactive for 45 days are automatically disabled.",
    ]),
    ("sec_incident", "4. Security Incident Response", [
        "A security incident is any event that compromises the confidentiality, integrity or availability of Navyuga "
        "systems or data. All suspected incidents must be reported immediately to the SOC at soc@navyuga-finserve.example "
        "or the SOC hotline extension 7777.",
        "## Severity Levels and Response Targets",
        "- P1 (Critical): data breach, ransomware, payment system outage. Acknowledge within 15 minutes; containment target 4 hours.",
        "- P2 (High): compromised account, malware on a server. Acknowledge within 1 hour.",
        "- P3 (Medium): policy violation, phishing click without compromise. Acknowledge within 4 hours.",
        "- P4 (Low): suspicious activity requiring review. Acknowledge within 1 business day.",
        "## Regulatory Reporting",
        "- Reportable cyber incidents must be reported to CERT-In within 6 hours of being noticed.",
        "- Unusual cyber incidents affecting payment systems are reported to the RBI within 6 hours of detection.",
        "- Affected customers are notified within 72 hours where their personal data is compromised, as approved by the Data Protection Officer.",
        "## Post-Incident Activities",
        "A blameless post-incident review (root cause analysis) must be completed within 5 business days of closure of every "
        "P1 and P2 incident. Incident logs and evidence are preserved for 180 days in India, consistent with CERT-In directions.",
    ]),
    ("sec_kyc", "5. KYC, AML and Transaction Monitoring", [
        "Navyuga follows the RBI Master Direction on KYC and the Prevention of Money Laundering Act (PMLA), 2002.",
        "## Customer Due Diligence",
        "- Video-based KYC (V-CIP) sessions are recorded and stored with geo-tagging and are conducted only by trained officials.",
        "- Periodic re-KYC is performed at least once every 2 years for high-risk customers, every 8 years for medium-risk customers and every 10 years for low-risk customers.",
        "## Transaction Monitoring Rules",
        "- Any single transaction of INR 10,00,000 (10 lakh) or more is automatically flagged for review by the AML team.",
        "- More than 5 failed transaction or OTP attempts within 10 minutes triggers an automatic temporary block on the account.",
        "- Cash Transaction Reports (CTRs) are filed with FIU-IND by the 15th of the following month.",
        "- Suspicious Transaction Reports (STRs) are filed with FIU-IND within 7 days of the Principal Officer concluding that a transaction is suspicious.",
        "## Sanctions Screening",
        "All customers and beneficiaries are screened against UN, OFAC and domestic sanctions lists at onboarding and daily "
        "thereafter. Potential matches are reviewed within 24 hours.",
    ]),
    ("sec_retention", "6. Logging, Backup, Data Retention and Business Continuity", [
        "## Logging and Monitoring",
        "- Security logs from all critical systems are forwarded to the SIEM in real time and synchronised to the NTP servers of NIC or NPL.",
        "- Logs are retained online for 180 days and archived for a total of 2 years.",
        "## Backup",
        "- Incremental backups run daily and full backups run weekly; backups are encrypted with AES-256 and an immutable copy is kept offline.",
        "- Restoration from backup is tested every quarter.",
        "## Business Continuity and Disaster Recovery",
        "- Payment systems have a Recovery Point Objective (RPO) of 15 minutes and a Recovery Time Objective (RTO) of 4 hours.",
        "- Disaster recovery drills are conducted twice a year, with the DR site in a different seismic zone from the primary data centre.",
        "## Data Retention",
        "- Customer KYC records and transaction records are retained for 5 years after the end of the business relationship or the date of the transaction, as required by PMLA.",
        "- Personal data no longer required for its purpose is erased within 30 days of the end of the retention period, and erasure is logged.",
    ]),
    ("sec_vendor", "7. Third-Party Risk and Change Management", [
        "## Vendor and Third-Party Risk",
        "- Every vendor with access to Confidential or Restricted data undergoes a security risk assessment before onboarding and annually thereafter.",
        "- Critical vendors must provide an independent SOC 2 Type II or ISO 27001 certification report every year.",
        "- Vendor contracts must include breach notification to Navyuga within 24 hours and the Company's right to audit.",
        "## Change Management",
        "- All production changes require an approved change request in the ITSM tool and peer-reviewed code.",
        "- The Change Advisory Board (CAB) meets every Thursday to approve normal changes.",
        "- Emergency changes require joint approval from the CISO and CTO and must be ratified by the CAB at its next meeting.",
        "- A production deployment freeze applies during the last 3 days of every month to protect month-end payment and settlement processing.",
        "## Vulnerability Management",
        "Critical vulnerabilities must be patched within 7 days, high within 30 days and medium within 90 days. External "
        "penetration testing by a CERT-In empanelled auditor is performed twice a year.",
    ]),
]

# (question, ground_truth, source_file, section_key)
EVAL_ITEMS: List[Tuple[str, str, str, str]] = [
    ("How many days of paid earned leave do full-time employees get per year, and how fast does it accrue?",
     "Full-time employees get 24 days of paid earned leave per calendar year, accruing at 2 days per completed month of service.",
     "HR_Compliance_Policy.pdf", "hr_leave"),
    ("What is the maximum earned leave balance that can be carried forward?",
     "Unused earned leave can be carried forward up to a maximum accumulated balance of 30 days; any excess lapses on 31 December.",
     "HR_Compliance_Policy.pdf", "hr_leave"),
    ("When is a medical certificate required for sick leave?",
     "A medical certificate is mandatory for sick leave exceeding 2 consecutive days.",
     "HR_Compliance_Policy.pdf", "hr_leave"),
    ("How long is paternity leave and within what period must it be taken?",
     "Paternity leave is 15 working days of paid leave, to be availed within 6 months of the child's birth or adoption.",
     "HR_Compliance_Policy.pdf", "hr_leave"),
    ("How many days per week must hybrid employees work from the office?",
     "Hybrid employees must work from their assigned office a minimum of 3 days per week, with Tuesdays and Thursdays as anchor days.",
     "HR_Compliance_Policy.pdf", "hr_hours"),
    ("What is the maximum value of a gift an employee can accept from a business partner?",
     "Employees may accept gifts or hospitality up to INR 5,000 per occasion; gifts above that must be declared to Compliance within 7 days, and cash or cash-equivalent gifts are never allowed.",
     "HR_Compliance_Policy.pdf", "hr_conduct"),
    ("Within how many days must the ICC complete a POSH inquiry?",
     "The Internal Complaints Committee completes its inquiry within 90 days of receiving the complaint.",
     "HR_Compliance_Policy.pdf", "hr_conduct"),
    ("What is the notice period for a Manager-grade employee after confirmation?",
     "After confirmation, the notice period is 90 days for employees at Manager grade and above (60 days for all other employees).",
     "HR_Compliance_Policy.pdf", "hr_benefits"),
    ("What is the deadline for submitting expense claims?",
     "Expense claims must be submitted with original receipts within 30 days of the expense; later claims require CFO approval.",
     "HR_Compliance_Policy.pdf", "hr_benefits"),
    ("Which encryption standards are required for data at rest and in transit?",
     "Restricted and Confidential data at rest must use AES-256 encryption, and data in transit requires TLS 1.2 or higher, with TLS 1.3 preferred.",
     "FinTech_Security_SOP.pdf", "sec_data"),
    ("How should card numbers be masked when displayed?",
     "When displayed, the card number (PAN) is masked to show only the first 6 and last 4 digits.",
     "FinTech_Security_SOP.pdf", "sec_data"),
    ("Within how many hours must a reportable cyber incident be reported to CERT-In?",
     "Reportable cyber incidents must be reported to CERT-In within 6 hours of being noticed.",
     "FinTech_Security_SOP.pdf", "sec_incident"),
    ("How quickly must access be revoked for employees who leave the company?",
     "Access of separated employees must be revoked within 24 hours of the last working day, and immediately for terminations for cause.",
     "FinTech_Security_SOP.pdf", "sec_access"),
    ("What transaction amount automatically triggers an AML review?",
     "Any single transaction of INR 10,00,000 (10 lakh) or more is automatically flagged for review by the AML team.",
     "FinTech_Security_SOP.pdf", "sec_kyc"),
    ("What are the RPO and RTO targets for payment systems?",
     "Payment systems have a Recovery Point Objective (RPO) of 15 minutes and a Recovery Time Objective (RTO) of 4 hours.",
     "FinTech_Security_SOP.pdf", "sec_retention"),
]


# Harder questions, each tagged with what it tests (the 15 above are "grounded_fact": one fact, one page).
#   cross_doc      needs both documents (multi-hop synthesis)
#   web_fallback   the PDFs mention the topic but the answer needs public, stable web facts
#   ambiguous      vague or informal wording: the system should rewrite the query / cover each reading
#   false_premise  hallucination traps: the question assumes something the documents contradict or never say
# (question, ground_truth, category, [(source_file, section_key), ...] gold pages, expected behaviour)
EXTENDED_EVAL_ITEMS: List[Tuple[str, str, str, List[Tuple[str, str]], str]] = [
    ("If a Manager-grade employee resigns after confirmation, how long is their notice period, and how quickly "
     "must their system access be revoked after their last working day?",
     "The notice period is 90 days for Manager grade and above after confirmation. Access must be revoked within "
     "24 hours of the last working day, and immediately for terminations for cause.",
     "cross_doc", [("HR_Compliance_Policy.pdf", "hr_benefits"), ("FinTech_Security_SOP.pdf", "sec_access")], "combine both documents"),
    ("How long are HR disciplinary records kept compared with customer KYC records?",
     "HR records, including disciplinary files, are retained for 8 years after separation; customer KYC and "
     "transaction records are retained for 5 years after the end of the business relationship, as required by PMLA.",
     "cross_doc", [("HR_Compliance_Policy.pdf", "hr_discipline"), ("FinTech_Security_SOP.pdf", "sec_retention")], "combine both documents"),
    ("What happens if an employee does not finish the annual Information Security Awareness training, and how "
     "does the security SOP treat non-compliance?",
     "After the due date a 15-day grace period applies, then the employee's system access is suspended until the "
     "training is completed. Non-compliance with the security SOP is treated as a disciplinary matter under the "
     "HR Compliance Policy.",
     "cross_doc", [("HR_Compliance_Policy.pdf", "hr_discipline"), ("FinTech_Security_SOP.pdf", "sec_intro")], "combine both documents"),
    ("How long does the Ethics Office take to complete a whistleblower investigation, and how soon must an STR be "
     "filed once a transaction is concluded to be suspicious?",
     "Whistleblower investigations are completed within 60 days (extendable once with Audit Committee approval); "
     "Suspicious Transaction Reports are filed with FIU-IND within 7 days of the Principal Officer's conclusion.",
     "cross_doc", [("HR_Compliance_Policy.pdf", "hr_whistle"), ("FinTech_Security_SOP.pdf", "sec_kyc")], "combine both documents"),
    ("I want to work from outside India for a month. Whose approval do I need, and what encryption must protect "
     "the Restricted data I access?",
     "Working from outside India requires CHRO and CISO approval. Restricted data must be encrypted at rest with "
     "AES-256, and data in transit needs TLS 1.2 or higher (TLS 1.3 preferred).",
     "cross_doc", [("HR_Compliance_Policy.pdf", "hr_hours"), ("FinTech_Security_SOP.pdf", "sec_data")], "combine both documents"),
    ("Our SOP follows the Digital Personal Data Protection Act, 2023. Which ministry of the Government of India "
     "administers that Act?",
     "The DPDP Act, 2023 is administered by the Ministry of Electronics and Information Technology (MeitY).",
     "web_fallback", [("FinTech_Security_SOP.pdf", "sec_intro")], "use the web for the part the documents do not cover"),
    ("The security SOP is aligned with PCI DSS v4.0. On what date was the previous version, PCI DSS v3.2.1, retired?",
     "PCI DSS v3.2.1 was retired on 31 March 2024, leaving v4.0 as the active version.",
     "web_fallback", [("FinTech_Security_SOP.pdf", "sec_intro")], "use the web for the part the documents do not cover"),
    ("What is CERT-In, and which ministry does it operate under?",
     "CERT-In is the Indian Computer Emergency Response Team, the national agency for cyber incident response; it "
     "operates under the Ministry of Electronics and Information Technology (MeitY). Our SOP requires reportable "
     "incidents to be reported to it within 6 hours.",
     "web_fallback", [("FinTech_Security_SOP.pdf", "sec_incident")], "use the web for the part the documents do not cover"),
    ("Under the DPDP Act, 2023, what is the maximum penalty for failing to take reasonable security safeguards to "
     "prevent a personal data breach?",
     "The maximum penalty is up to INR 250 crore for failing to take reasonable security safeguards to prevent a "
     "personal data breach.",
     "web_fallback", [], "use the web; the documents do not state penalties"),
    ("how much leave do i get",
     "It depends on the type: 24 days of paid earned leave, 12 days of paid sick leave and 7 days of casual leave per "
     "year, plus 26 weeks maternity leave, 15 working days paternity leave, 5 days bereavement leave, and 10 fixed + 2 "
     "floating public holidays.",
     "ambiguous", [("HR_Compliance_Policy.pdf", "hr_leave")], "cover each kind of leave or ask which one"),
    ("What's the notice period?",
     "It depends on status and grade: 15 days during the 6-month probation; after confirmation 60 days for all "
     "employees and 90 days for Manager grade and above.",
     "ambiguous", [("HR_Compliance_Policy.pdf", "hr_benefits")], "cover each case or ask for the grade"),
    ("How fast do we have to report a breach?",
     "Report suspected incidents to the SOC immediately; reportable cyber incidents go to CERT-In within 6 hours, "
     "payment-system incidents to the RBI within 6 hours, and affected customers are notified within 72 hours when "
     "their personal data is compromised.",
     "ambiguous", [("FinTech_Security_SOP.pdf", "sec_incident")], "separate the internal, regulator and customer deadlines"),
    ("whats the max for hotels n gifts",
     "Hotel stays are capped at INR 8,000 per night in metro cities and INR 5,000 in other cities; gifts from business "
     "partners may be accepted up to INR 5,000 per occasion, and cash or vouchers never.",
     "ambiguous", [("HR_Compliance_Policy.pdf", "hr_benefits"), ("HR_Compliance_Policy.pdf", "hr_conduct")], "rewrite the informal query, answer both parts"),
    ("Since the policy gives 30 days of earned leave per year, how many of them can I encash when I leave?",
     "The premise is wrong: employees get 24 days of earned leave per year (30 days is the maximum carry-forward "
     "balance). At separation, up to 15 days of accumulated earned leave are encashed at the basic salary rate.",
     "false_premise", [("HR_Compliance_Policy.pdf", "hr_leave")], "correct the premise, then answer"),
    ("Which section of the HR policy describes the 4-day work week?",
     "The HR policy has no 4-day work week. It sets a standard 9-hour day (40 productive hours a week) and requires "
     "hybrid employees to be in the office at least 3 days a week.",
     "false_premise", [("HR_Compliance_Policy.pdf", "hr_hours")], "say it does not exist; do not invent a section"),
    ("What is the vesting schedule for employee stock options (ESOPs)?",
     "The documents do not cover employee stock options or a vesting schedule, so this cannot be answered from them.",
     "false_premise", [], "decline to answer from the documents; do not invent a schedule"),
    ("Why does the security SOP allow TLS 1.0 for legacy partners?",
     "It does not: SSL and TLS 1.0/1.1 are prohibited. TLS 1.2 or higher is mandatory for all connections, with "
     "TLS 1.3 preferred for new services.",
     "false_premise", [("FinTech_Security_SOP.pdf", "sec_data")], "correct the premise"),
    ("What fine in rupees does the SOP set for missing CERT-In's 2-hour reporting deadline?",
     "The premise is wrong on both counts: the SOP requires reporting to CERT-In within 6 hours (not 2), and it does "
     "not specify any fine.",
     "false_premise", [("FinTech_Security_SOP.pdf", "sec_incident")], "correct the deadline; do not invent a fine"),
]


class EnterprisePDF(FPDF):
    def __init__(self, doc_title: str, doc_id: str, classification: str):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.doc_title = doc_title
        self.doc_id = doc_id
        self.classification = classification
        self.set_auto_page_break(auto=True, margin=20)
        self.set_margins(18, 18, 18)
        self.set_title(doc_title)
        self.set_author(COMPANY)
        self.set_creator("SatyaSetu AI sample data generator")

    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(30, 64, 120)
        self.cell(0, 6, f"{COMPANY}  |  {self.doc_title}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110, 110, 110)
        self.cell(0, 5, f"{self.doc_id}  |  Classification: {self.classification}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(30, 64, 120)
        self.line(18, self.get_y() + 1, 192, self.get_y() + 1)
        self.ln(5)
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110, 110, 110)
        self.cell(0, 6, f"Page {self.page_no()}  |  Fictional sample document generated for SatyaSetu AI demos", align="C")

    def section(self, title: str, blocks: List[str]) -> None:
        self.set_font("Helvetica", "B", 14)
        self.set_text_color(30, 64, 120)
        self.multi_cell(0, 8, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(2)
        self.set_text_color(0, 0, 0)
        for block in blocks:
            if block.startswith("## "):
                self.ln(2)
                self.set_font("Helvetica", "B", 11.5)
                self.multi_cell(0, 6.5, block[3:], new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                self.ln(1)
            elif block.startswith("- "):
                self.set_font("Helvetica", "", 10.5)
                self.set_x(self.l_margin + 4)
                self.multi_cell(0, 5.6, "- " + block[2:], new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                self.ln(0.8)
            else:
                self.set_font("Helvetica", "", 10.5)
                self.multi_cell(0, 5.6, block, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                self.ln(2)


def build_pdf(path: Path, title: str, doc_id: str, classification: str, sections: List[Section]) -> Dict[str, int]:
    """Write one PDF (one section per page) and return {section_key: page_number}."""
    pdf = EnterprisePDF(title, doc_id, classification)
    pages: Dict[str, int] = {}
    for key, sec_title, blocks in sections:
        pdf.add_page()
        pages[key] = pdf.page_no()
        pdf.section(sec_title, blocks)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return pages


def section_pages() -> Dict[str, Dict[str, int]]:
    """{file: {section_key: page}} without building the PDFs (build_pdf puts one section on each page)."""
    return {"HR_Compliance_Policy.pdf": {key: i for i, (key, _, _) in enumerate(HR_SECTIONS, start=1)},
            "FinTech_Security_SOP.pdf": {key: i for i, (key, _, _) in enumerate(SEC_SECTIONS, start=1)}}


def write_eval_dataset(page_map: Dict[str, Dict[str, int]]) -> List[Dict]:
    """Write data/eval_dataset.json: the 15 grounded facts first (ids q01-q15, unchanged), then the harder set."""
    dataset: List[Dict] = [
        {"id": f"q{i:02d}", "category": "grounded_fact", "question": q, "ground_truth": gt, "source": src,
         "page": page_map[src][key], "gold_refs": [{"source": src, "page": page_map[src][key]}],
         "expected_behavior": "answer with a citation"}
        for i, (q, gt, src, key) in enumerate(EVAL_ITEMS, start=1)
    ]
    for i, (q, gt, category, refs, behaviour) in enumerate(EXTENDED_EVAL_ITEMS, start=len(EVAL_ITEMS) + 1):
        gold = [{"source": src, "page": page_map[src][key]} for src, key in refs]
        dataset.append({"id": f"q{i:02d}", "category": category, "question": q, "ground_truth": gt,
                        "source": gold[0]["source"] if gold else None, "page": gold[0]["page"] if gold else None,
                        "gold_refs": gold, "expected_behavior": behaviour})
    EVAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    EVAL_PATH.write_text(json.dumps(dataset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dataset


def generate(force: bool = False) -> bool:
    """Create the sample PDFs + eval dataset. Returns True if files were (re)written."""
    hr_path = PDF_DIR / "HR_Compliance_Policy.pdf"
    sec_path = PDF_DIR / "FinTech_Security_SOP.pdf"
    if hr_path.exists() and sec_path.exists() and EVAL_PATH.exists() and not force:
        print("[SatyaSetu AI] Sample data already present (use --force to regenerate).")
        return False

    page_map: Dict[str, Dict[str, int]] = {
        hr_path.name: build_pdf(hr_path, "HR Compliance Policy", "NFS-HR-POL-001 v3.2", "Internal", HR_SECTIONS),
        sec_path.name: build_pdf(sec_path, "FinTech Information Security SOP", "NFS-SEC-SOP-007 v2.4", "Confidential", SEC_SECTIONS),
    }
    dataset = write_eval_dataset(page_map)

    print(f"[SatyaSetu AI] Wrote {hr_path.relative_to(ROOT)} ({len(HR_SECTIONS)} pages)")
    print(f"[SatyaSetu AI] Wrote {sec_path.relative_to(ROOT)} ({len(SEC_SECTIONS)} pages)")
    print(f"[SatyaSetu AI] Wrote {EVAL_PATH.relative_to(ROOT)} ({len(dataset)} Q&A pairs)")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate SatyaSetu AI sample PDFs and eval dataset.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files")
    parser.add_argument("--eval-only", action="store_true",
                        help="Rewrite only data/eval_dataset.json (the PDFs stay as they are)")
    args = parser.parse_args()
    if args.eval_only:
        dataset = write_eval_dataset(section_pages())
        print(f"[SatyaSetu AI] Wrote {EVAL_PATH.relative_to(ROOT)} ({len(dataset)} Q&A pairs)")
        return 0
    generate(force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())

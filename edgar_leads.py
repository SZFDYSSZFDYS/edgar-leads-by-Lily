"""
EDGAR Lead Extractor
====================
Given a stock ticker, extracts:
  - Company phone number (from SEC structured data)
  - CEO name (parsed from the latest 10-K or DEF 14A filing)

Usage:
    python edgar_leads.py AAPL
    python edgar_leads.py AAPL MSFT TSLA NVDA
"""

import requests
from bs4 import BeautifulSoup
import re
import time
import sys

# -------------------------------------------------
# SEC requires a User-Agent with your name & email.
# Update this before running!
# -------------------------------------------------
HEADERS = {"User-Agent": "EdgarLeads sales-lead-tool@example.com"}

# Throttle between SEC requests (max 10/sec allowed)
REQUEST_DELAY = 0.15


def get_cik(ticker: str) -> str:
    """Convert a ticker symbol to a zero-padded 10-digit CIK."""
    url = "https://www.sec.gov/files/company_tickers.json"
    resp = requests.get(url, headers=HEADERS)
    resp.raise_for_status()
    for entry in resp.json().values():
        if entry["ticker"].upper() == ticker.upper():
            return str(entry["cik_str"]).zfill(10)
    raise ValueError(f"Ticker '{ticker}' not found in SEC database")


def get_company_submissions(cik: str) -> dict:
    """Fetch structured company data from the EDGAR submissions API."""
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    resp = requests.get(url, headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


def find_latest_filing(filings: dict, form_types: list) -> dict | None:
    """Find the most recent filing matching one of the given form types."""
    for i, form in enumerate(filings["form"]):
        if form in form_types:
            return {
                "form": form,
                "accession": filings["accessionNumber"][i],
                "primary_doc": filings["primaryDocument"][i],
                "date": filings["filingDate"][i],
            }
    return None


def download_filing_text(cik: str, accession: str, primary_doc: str) -> str:
    """
    Download a filing and return clean flat text.
    Unwraps inline HTML tags (span, b, i, etc.) before extracting
    to prevent names from being split across elements.
    """
    cik_num = cik.lstrip("0")
    acc_no_dashes = accession.replace("-", "")
    url = (
        f"https://www.sec.gov/Archives/edgar/data/"
        f"{cik_num}/{acc_no_dashes}/{primary_doc}"
    )
    resp = requests.get(url, headers=HEADERS)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Remove script/style tags entirely
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()

    # Unwrap inline tags so their text merges with surrounding text
    # This fixes "S" + "ATYA" + " " + "N" + "ADELLA" → "SATYA NADELLA"
    for tag in soup.find_all(["span", "b", "i", "strong", "em", "font", "u", "sub", "sup"]):
        tag.unwrap()

    # Now extract text — block elements get spaces, inline text stays merged
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r'\s+', ' ', text)  # normalize whitespace
    return text


def _clean_name(raw: str) -> str:
    """Clean up a raw extracted name: strip junk, title-case ALL CAPS."""
    name = raw.strip()
    name = re.sub(r'^[\(/s]+', '', name)   # strip leading /s/ or parens
    name = name.strip().strip("().,")
    name = re.sub(r'\s+', ' ', name)       # collapse whitespace
    # Strip common prefixes
    name = re.sub(r'^(?:Mr\.?|Ms\.?|Mrs\.?|Dr\.?)\s+', '', name)
    # Strip trailing title words that got captured
    name = re.sub(r'\s+(?:Chair|Chairman|Director|President|Senior|Vice|Officer|Co-)$', '', name, flags=re.IGNORECASE)
    # Fix duplicated names: "Jen-Hsun Huang Jen-Hsun Huang" → "Jen-Hsun Huang"
    # Also handles "Huang Jen-Hsun Huang" where last name repeats at start
    words = name.split()
    half = len(words) // 2
    if len(words) >= 4 and len(words) % 2 == 0 and words[:half] == words[half:]:
        name = " ".join(words[:half])
    elif len(words) >= 3 and words[0] == words[-1]:
        name = " ".join(words[1:])
    # Title-case ALL CAPS names: "JAMES DIMON" -> "James Dimon"
    words = name.split()
    result = []
    for w in words:
        if len(w) > 2 and w == w.upper() and w.isalpha():
            result.append(w.title())
        else:
            result.append(w)
    return " ".join(result)


def _looks_like_name(text: str) -> bool:
    """Check if a string looks like a person's name (2-4 capitalized words)."""
    words = text.split()
    if len(words) < 2 or len(words) > 5:
        return False
    if len(text) > 50:
        return False

    # Reject company/entity words
    bad_words = {
        "llp", "llc", "inc", "corp", "corporation", "company", "partners",
        "group", "holdings", "services", "limited", "ltd", "plc", "lp",
        "officer", "chief", "executive", "principal", "chairman", "director",
        "president", "certification", "pursuant", "section", "act", "the",
        "our", "this", "consumer", "banking", "investment", "management",
        "global", "digital", "corporate", "financial", "vice", "senior",
        "report", "annual", "form", "item", "part", "table", "filed",
        "date", "title", "signature", "february", "march", "april", "may",
        "june", "july", "august", "september", "october", "november",
        "december", "january", "monday", "tuesday", "wednesday",
    }
    for w in words:
        if w.lower() in bad_words:
            return False

    # First word must be a full name (not a single letter/initial)
    # Rejects broken names like "S Atya N Adella"
    if len(words[0].rstrip('.')) <= 1:
        return False

    # Last word must also be a full name (not an initial)
    if len(words[-1].rstrip('.')) <= 1:
        return False

    # At most one middle initial allowed
    initials = sum(1 for w in words if re.match(r'^[A-Z]\.?$', w))
    if initials > 1:
        return False

    # Each word should start with uppercase (after cleaning)
    for w in words:
        # Allow initials: "D." "J." "A"
        if re.match(r'^[A-Z]\.?$', w):
            continue
        if not w[0].isupper():
            return False
        # Must have at least one lowercase letter (reject "CEO", "LLP")
        if len(w) > 2 and not re.search(r'[a-z]', w):
            return False

    return True


def extract_ceo_info(flat: str) -> str | None:
    """
    Extract CEO name from filing text (flat, space-separated).

    Searches bottom-up for the most reliable "Chief Executive Officer"
    mention (signature block > bio section > inline) and extracts the
    name from the surrounding context.
    """

    # Find all "Chief Executive Officer" positions
    ceo_pattern = re.compile(r'Chief\s+Executive\s+Officer', re.IGNORECASE)
    matches = list(ceo_pattern.finditer(flat))

    if not matches:
        return None

    # Search bottom-up (signature block at end is most reliable).
    # Try patterns in order of reliability:
    #   1. Printed name AFTER the title (cleanest source)
    #   2. Executive bio "Name, age" BEFORE the title
    #   3. Name directly BEFORE title text
    #   4. /s/ signature BEFORE the title (most prone to HTML splitting)

    # --- PASS 1: In the SIGNATURE AREA (last 15% of text), look for ---
    # --- printed name AFTER each CEO title mention.                 ---
    sig_start = int(len(flat) * 0.85)
    sig_matches = [m for m in matches if m.start() >= sig_start]

    for m in reversed(sig_matches):
        pos = m.start()
        end = m.end()
        before_short = flat[max(0, pos - 60):pos]

        # Skip certification/exhibit references
        if re.search(r'Certification|Exhibit|Schedule|code of ethics', before_short, re.IGNORECASE):
            continue

        # Grab up to 100 chars after the title
        after = flat[end:min(len(flat), end + 100)]

        # "Chief Executive Officer [)(Principal Executive Officer)] [date] Name"
        name_after = re.search(
            r'^[)\s,]*(?:\(Principal\s+Executive\s+Officer\))?[)\s,]*'
            r'(?:(?:February|March|April|May|June|July|August|September|October|November|December|January)\s+\d+[,\s]*\d*\s*)?'
            r'\(?\s*([A-Z][a-zA-Z.\-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z.\-]+)\s*\)?',
            after,
        )
        if name_after:
            candidate = _clean_name(name_after.group(1))
            if _looks_like_name(candidate):
                return candidate

    # --- PASS 2: Look for "Name, age" bio pattern BEFORE each CEO mention ---
    for m in reversed(matches):
        pos = m.start()
        before = flat[max(0, pos - 300):pos]

        if re.search(r'Certification|Exhibit|Schedule|code of ethics', before[-60:], re.IGNORECASE):
            continue

        bio = re.search(
            r'([A-Z][a-zA-Z.\-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z.\-]+)\s*,\s*\d{2}\b',
            before,
        )
        if bio:
            candidate = _clean_name(bio.group(1))
            if _looks_like_name(candidate):
                return candidate

    # --- PASS 3: Look for "Name [Chairman and] Chief Executive Officer" BEFORE ---
    for m in reversed(matches):
        pos = m.start()
        before = flat[max(0, pos - 150):pos]

        if re.search(r'Certification|Exhibit|Schedule|code of ethics', before[-60:], re.IGNORECASE):
            continue

        name_before = re.search(
            r'([A-Z][a-zA-Z.\-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z.\-]+(?:\s+[A-Z][a-zA-Z.\-]+)?)\s*,?\s*'
            r'(?:(?:Chairman|Director|President|Chair|Vice|Co-|Senior|and|&|,)\s*)*\s*$',
            before,
        )
        if name_before:
            candidate = _clean_name(name_before.group(1))
            if _looks_like_name(candidate):
                return candidate

    # --- PASS 4: /s/ signature pattern (last resort, most fragile) ---
    for m in reversed(matches):
        pos = m.start()
        before = flat[max(0, pos - 150):pos]

        if re.search(r'Certification|Exhibit|Schedule', before[-60:], re.IGNORECASE):
            continue

        sig = re.search(
            r'/s/\s*(.{3,50}?)\s*(?:,?\s*(?:Chairman|Director|President|Chair)\s*(?:,?\s*(?:and|&)\s*)?)*\s*$',
            before,
        )
        if sig:
            candidate = _clean_name(sig.group(1))
            if _looks_like_name(candidate):
                return candidate

    # --- PASS 5: Fallback to "Principal Executive Officer" ---
    peo_matches = list(re.finditer(r'Principal\s+Executive\s+Officer', flat))
    for m in reversed(peo_matches):
        end = m.end()
        after = flat[end:min(len(flat), end + 150)]

        name_after = re.search(
            r'^[)\s,]*\(?\s*([A-Z][a-zA-Z.\-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z.\-]+)\s*\)?',
            after,
        )
        if name_after:
            candidate = _clean_name(name_after.group(1))
            if _looks_like_name(candidate):
                return candidate

    return None


def lookup(ticker: str) -> dict:
    """Main function: given a ticker, return company phone and CEO name."""
    print(f"\n{'='*50}")
    print(f"  Looking up: {ticker.upper()}")
    print(f"{'='*50}")

    # Step 1: Ticker -> CIK
    try:
        cik = get_cik(ticker)
    except ValueError as e:
        print(f"  ERROR: {e}")
        return {"ticker": ticker, "company": None, "phone": None, "ceo": None}
    time.sleep(REQUEST_DELAY)

    # Step 2: Get structured company data (phone number is here)
    submissions = get_company_submissions(cik)
    company_name = submissions.get("name", "N/A")
    phone = submissions.get("phone", "N/A")

    print(f"  Company : {company_name}")
    print(f"  Phone   : {phone}")
    time.sleep(REQUEST_DELAY)

    # Step 3: Find the latest 10-K (best source for CEO name)
    recent = submissions["filings"]["recent"]
    filing = find_latest_filing(recent, ["10-K", "10-K/A"])

    if not filing:
        print("  No 10-K found, trying proxy statement (DEF 14A)...")
        filing = find_latest_filing(recent, ["DEF 14A", "DEF 14A/A"])

    if not filing:
        print("  WARNING: No suitable filing found for CEO extraction.")
        return {"ticker": ticker, "company": company_name, "phone": phone, "ceo": None}

    print(f"  Filing  : {filing['form']} (filed {filing['date']})")
    time.sleep(REQUEST_DELAY)

    # Step 4: Download and parse the filing for CEO name
    print("  Downloading filing... ", end="", flush=True)
    text = download_filing_text(cik, filing["accession"], filing["primary_doc"])
    print(f"({len(text):,} chars)")

    ceo = extract_ceo_info(text)

    if ceo:
        print(f"  CEO     : {ceo}")
    else:
        print("  CEO     : (could not extract)")

    print(f"{'-'*50}")

    return {
        "ticker": ticker.upper(),
        "company": company_name,
        "phone": phone,
        "ceo": ceo,
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python edgar_leads.py TICKER [TICKER2 TICKER3 ...]")
        print("Example: python edgar_leads.py AAPL MSFT TSLA")
        sys.exit(1)

    tickers = sys.argv[1:]
    results = []

    for t in tickers:
        result = lookup(t)
        results.append(result)

    # Print summary
    print(f"\n{'='*70}")
    print(f"  SUMMARY -- {len(results)} ticker(s)")
    print(f"{'='*70}")
    print(f"  {'Ticker':<8} {'CEO':<30} {'Phone':<18}")
    print(f"  {'------':<8} {'------':<30} {'------':<18}")
    for r in results:
        ceo = r["ceo"] or "(not found)"
        phone = r["phone"] or "N/A"
        print(f"  {r['ticker']:<8} {ceo:<30} {phone:<18}")
    print()


if __name__ == "__main__":
    main()

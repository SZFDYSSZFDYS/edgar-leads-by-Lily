"""
EDGAR Lead Extractor - Web UI
==============================
Streamlit web app that extracts CEO name and company phone
from SEC EDGAR filings, given a stock ticker.

Run locally:  streamlit run app.py
"""

import streamlit as st
import pandas as pd
from edgar_leads import (
    get_cik,
    get_company_submissions,
    find_latest_filing,
    download_filing_text,
    extract_ceo_info,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="EDGAR Lead Extractor",
    page_icon="📇",
    layout="centered",
)

# ---------------------------------------------------------------------------
# Custom CSS for a cleaner, more modern look
# ---------------------------------------------------------------------------
st.markdown("""
<style>
    /* Main container */
    .block-container { max-width: 720px; padding-top: 2rem; }

    /* Hero header */
    .hero {
        text-align: center;
        padding: 1.5rem 0 0.5rem 0;
    }
    .hero h1 {
        font-size: 2.2rem;
        font-weight: 700;
        margin-bottom: 0.2rem;
    }
    .hero p {
        color: #888;
        font-size: 1.05rem;
        margin-top: 0;
    }

    /* Result cards */
    .result-card {
        background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 1.5rem 1.8rem;
        margin: 1rem 0;
    }
    .result-card .company-name {
        font-size: 1.4rem;
        font-weight: 700;
        color: #1e293b;
        margin-bottom: 0.8rem;
    }
    .result-card .info-row {
        display: flex;
        align-items: center;
        padding: 0.45rem 0;
        font-size: 1.05rem;
    }
    .result-card .info-label {
        color: #64748b;
        font-weight: 600;
        min-width: 110px;
    }
    .result-card .info-value {
        color: #0f172a;
        font-weight: 500;
    }
    .result-card .info-value.highlight {
        color: #2563eb;
        font-weight: 700;
    }
    .result-card .divider {
        border-top: 1px solid #e2e8f0;
        margin: 0.5rem 0;
    }

    /* Status badge */
    .badge {
        display: inline-block;
        padding: 0.15rem 0.6rem;
        border-radius: 6px;
        font-size: 0.82rem;
        font-weight: 600;
    }
    .badge-green { background: #dcfce7; color: #166534; }
    .badge-yellow { background: #fef9c3; color: #854d0e; }
    .badge-red { background: #fee2e2; color: #991b1b; }

    /* Footer */
    .footer {
        text-align: center;
        color: #94a3b8;
        font-size: 0.82rem;
        padding: 2rem 0 1rem 0;
    }

    /* Hide Streamlit's default menu & footer */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.markdown("""
<div class="hero">
    <h1>📇 EDGAR Lead Extractor</h1>
    <p>Enter a stock ticker to pull CEO name &amp; company phone from SEC filings</p>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Input area (wrapped in a form so text + button submit together)
# ---------------------------------------------------------------------------
with st.form("search_form"):
    col1, col2 = st.columns([3, 1])
    with col1:
        ticker_input = st.text_input(
            "Stock Ticker(s)",
            placeholder="e.g. AAPL, MSFT, TSLA",
            label_visibility="collapsed",
        )
    with col2:
        search_clicked = st.form_submit_button(
            "🔍  Search", use_container_width=True, type="primary"
        )

st.caption("Enter one or multiple tickers separated by commas or spaces.")

# ---------------------------------------------------------------------------
# Lookup logic (cached to avoid re-fetching on re-renders)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner=False)
def fetch_lead(ticker: str) -> dict:
    """Fetch lead data for a single ticker. Results cached for 10 min."""
    result = {
        "ticker": ticker.upper(),
        "company": None,
        "phone": None,
        "ceo": None,
        "filing_type": None,
        "filing_date": None,
        "error": None,
    }

    try:
        cik = get_cik(ticker)
    except ValueError as e:
        result["error"] = str(e)
        return result

    submissions = get_company_submissions(cik)
    result["company"] = submissions.get("name", "N/A")
    result["phone"] = submissions.get("phone", "N/A")

    # Find filing
    recent = submissions["filings"]["recent"]
    filing = find_latest_filing(recent, ["10-K", "10-K/A"])
    if not filing:
        filing = find_latest_filing(recent, ["DEF 14A", "DEF 14A/A"])
    if not filing:
        result["error"] = "No 10-K or proxy statement found"
        return result

    result["filing_type"] = filing["form"]
    result["filing_date"] = filing["date"]

    # Download & extract
    text = download_filing_text(cik, filing["accession"], filing["primary_doc"])
    result["ceo"] = extract_ceo_info(text)

    return result


def render_result_card(r: dict):
    """Render a single result as a styled card."""
    if r["error"]:
        st.markdown(f"""
        <div class="result-card" style="border-left: 4px solid #ef4444;">
            <div class="company-name">{r['ticker']}</div>
            <div class="info-row">
                <span class="badge badge-red">Error</span>&nbsp;&nbsp;{r['error']}
            </div>
        </div>
        """, unsafe_allow_html=True)
        return

    ceo_html = r["ceo"] or '<span class="badge badge-yellow">Could not extract</span>'
    ceo_class = "highlight" if r["ceo"] else ""

    phone_display = r["phone"] or "N/A"

    # Format phone number if it's just digits
    if phone_display.replace("-", "").replace("(", "").replace(")", "").replace(" ", "").isdigit():
        digits = phone_display.replace("-", "").replace("(", "").replace(")", "").replace(" ", "")
        if len(digits) == 10:
            phone_display = f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"

    filing_info = ""
    if r["filing_type"]:
        filing_info = f'<div class="info-row"><span class="info-label">Source</span><span class="info-value">{r["filing_type"]} filed {r["filing_date"]}</span></div>'

    st.markdown(f"""
    <div class="result-card">
        <div class="company-name">{r.get('company', r['ticker'])}</div>
        <div class="info-row">
            <span class="info-label">Ticker</span>
            <span class="info-value">{r['ticker']}</span>
        </div>
        <div class="divider"></div>
        <div class="info-row">
            <span class="info-label">CEO</span>
            <span class="info-value {ceo_class}">{ceo_html}</span>
        </div>
        <div class="info-row">
            <span class="info-label">Phone</span>
            <span class="info-value">{phone_display}</span>
        </div>
        {filing_info}
    </div>
    """, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Execute search
# ---------------------------------------------------------------------------
if search_clicked and ticker_input.strip():
    # Parse tickers (comma or space separated)
    raw = ticker_input.strip().upper()
    tickers = [t.strip() for t in raw.replace(",", " ").split() if t.strip()]

    if not tickers:
        st.warning("Please enter at least one ticker symbol.")
    elif len(tickers) > 10:
        st.warning("Please enter 10 or fewer tickers at a time.")
    else:
        results = []
        progress = st.progress(0, text="Searching...")

        for i, t in enumerate(tickers):
            progress.progress(
                (i) / len(tickers),
                text=f"Looking up **{t}**... ({i+1}/{len(tickers)})",
            )
            r = fetch_lead(t)
            results.append(r)

        progress.progress(1.0, text="Done!")

        # --- Render cards ---
        st.markdown("---")
        for r in results:
            render_result_card(r)

        # --- Summary table ---
        if len(results) > 1:
            st.markdown("### Summary")
            df = pd.DataFrame([
                {
                    "Ticker": r["ticker"],
                    "Company": r.get("company") or "-",
                    "CEO": r.get("ceo") or "-",
                    "Phone": r.get("phone") or "-",
                }
                for r in results
            ])
            st.dataframe(df, use_container_width=True, hide_index=True)

        # --- Download button ---
        csv_rows = []
        for r in results:
            csv_rows.append({
                "Ticker": r["ticker"],
                "Company": r.get("company") or "",
                "CEO": r.get("ceo") or "",
                "Phone": r.get("phone") or "",
                "Filing": r.get("filing_type") or "",
                "Filing Date": r.get("filing_date") or "",
            })
        csv_df = pd.DataFrame(csv_rows)
        csv_data = csv_df.to_csv(index=False)

        st.download_button(
            label="📥  Download results as CSV",
            data=csv_data,
            file_name="edgar_leads.csv",
            mime="text/csv",
            use_container_width=True,
        )

# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------
st.markdown("""
<div class="footer">
    Data sourced from SEC EDGAR (free, public API) &bull; No API key required<br>
    Phone numbers are from company filings &bull; CEO names extracted from 10-K annual reports
</div>
""", unsafe_allow_html=True)

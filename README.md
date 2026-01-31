# Payment Reconciliation Tool

A Streamlit web app that matches MT940 bank transactions against SAP S4 HANA outstanding invoices.

## Features

- **MT940 Parsing**: Reads standard MT940 bank statement files
- **Smart Extraction**: Uses regex + AI (Claude) to extract invoice/customer numbers from messy payment comments
- **Multi-level Matching**:
  1. Direct invoice number match (high confidence)
  2. Customer number match (high confidence)
  3. Fuzzy name matching (needs review)
- **SAP-ready Output**: Generates CSV files in SAP import format

## How It Works

```
MT940 Bank File + SAP Outstanding Invoices CSV
                    ↓
         Parse & Extract Identifiers
                    ↓
    ┌───────────────┼───────────────┐
    ↓               ↓               ↓
 Matched        Review         Unmatched
 (Invoice/     (Name          (Manual
  Customer     fuzzy          review)
  match)       match)
    ↓               ↓               ↓
    └───────────────┴───────────────┘
                    ↓
            Download CSVs
                    ↓
         Import to SAP HANA
```

## Deployment to Streamlit Cloud

### 1. Create a GitHub Repository

```bash
# Initialize git repo
git init
git add .
git commit -m "Initial commit"

# Create repo on GitHub, then:
git remote add origin https://github.com/YOUR_USERNAME/payment-reconciliation.git
git push -u origin main
```

### 2. Deploy on Streamlit Cloud

1. Go to [share.streamlit.io](https://share.streamlit.io)
2. Sign in with GitHub
3. Click "New app"
4. Select your repository
5. Set main file path: `app.py`
6. Click "Deploy"

### 3. Configure API Key (Optional)

For AI-powered extraction, users can enter their Claude API key in the sidebar.

Alternatively, set it as a secret in Streamlit Cloud:
1. Go to your app settings
2. Click "Secrets"
3. Add: `ANTHROPIC_API_KEY = "your-key-here"`

## Local Development

```bash
# Install dependencies
pip install -r requirements.txt

# Run the app
streamlit run app.py
```

## File Formats

### MT940 Input
Standard SWIFT MT940 format with:
- `:61:` Transaction lines
- `:86:` Detail/comment lines

### SAP CSV Input
```csv
Customer number,Invoice number,Outstanding amount,Customer name
06-00012345,09-001234,500.00,ABC Trading Pte Ltd
```

### SAP CSV Output (Matched)
Same format as input, ready for SAP import.

## Matching Logic

### Invoice Number Pattern
- Format: `09-XXXXXX` (6 digits)
- Variations handled: `09123456`, `INV09-123456`, `invoice 09-123456`

### Customer Number Pattern
- Format: `06-XXXXXXXX` (8 digits)
- Variations handled: `0612345678`, `customer number 06-12345678`

### Fuzzy Name Matching
- Uses token_sort_ratio from rapidfuzz
- Default threshold: 85%
- Configurable in sidebar

## Cost Estimate

With AI extraction enabled:
- ~100 transactions/day
- ~$0.30-0.50/day using Claude Haiku
- Processing time: ~2-3 minutes

## License

MIT

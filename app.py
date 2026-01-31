"""
Payment Reconciliation Tool
Matches MT940 bank transactions against SAP outstanding invoices
"""

import streamlit as st
import pandas as pd
import re
import io
from datetime import datetime
from typing import Optional, Tuple, List, Dict
from rapidfuzz import fuzz, process
import anthropic

# Page config
st.set_page_config(
    page_title="Payment Reconciliation Tool",
    page_icon="💰",
    layout="wide"
)

# Custom CSS for better UI
st.markdown("""
<style>
    .stAlert {
        margin-top: 1rem;
    }
    .match-high {
        background-color: #d4edda;
        padding: 0.5rem;
        border-radius: 0.25rem;
    }
    .match-review {
        background-color: #fff3cd;
        padding: 0.5rem;
        border-radius: 0.25rem;
    }
    .match-none {
        background-color: #f8d7da;
        padding: 0.5rem;
        border-radius: 0.25rem;
    }
</style>
""", unsafe_allow_html=True)


class MT940Parser:
    """Parse MT940 bank statement files"""
    
    def parse(self, content: str) -> List[Dict]:
        """Parse MT940 content and return list of transactions"""
        transactions = []
        
        # Split into individual statement blocks
        # Find all :61: transaction lines and their corresponding :86: details
        lines = content.split('\n')
        
        current_transaction = None
        
        for line in lines:
            line = line.strip()
            
            # Transaction line :61:
            if line.startswith(':61:'):
                if current_transaction:
                    transactions.append(current_transaction)
                
                # Parse :61: line
                # Format: :61:YYMMDD[C/D]Amount[N]TransactionType[Reference]
                transaction_data = line[4:]  # Remove :61:
                
                current_transaction = {
                    'raw_61': line,
                    'raw_86': '',
                    'date': '',
                    'amount': 0.0,
                    'reference': '',
                    'comment': ''
                }
                
                # Extract date (first 6 chars after :61:)
                if len(transaction_data) >= 6:
                    date_str = transaction_data[:6]
                    try:
                        current_transaction['date'] = f"20{date_str[:2]}-{date_str[2:4]}-{date_str[4:6]}"
                    except:
                        current_transaction['date'] = date_str
                
                # Extract amount - look for pattern like C500,00 or D1250,50
                amount_match = re.search(r'[CD](\d+[,.]?\d*)', transaction_data)
                if amount_match:
                    amount_str = amount_match.group(1).replace(',', '.')
                    try:
                        current_transaction['amount'] = float(amount_str)
                    except:
                        current_transaction['amount'] = 0.0
                
                # Extract reference - everything after //
                if '//' in transaction_data:
                    current_transaction['reference'] = transaction_data.split('//')[-1]
                
                # Also capture any text after NTRF or similar
                ntrf_match = re.search(r'NTRF(.+?)(?://|$)', transaction_data)
                if ntrf_match:
                    current_transaction['comment'] = ntrf_match.group(1).strip()
            
            # Detail line :86:
            elif line.startswith(':86:') and current_transaction:
                current_transaction['raw_86'] = line
                current_transaction['comment'] = line[4:]  # Remove :86:
        
        # Don't forget the last transaction
        if current_transaction:
            transactions.append(current_transaction)
        
        return transactions


class IdentifierExtractor:
    """Extract invoice and customer numbers from unstructured text"""
    
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key
        self.client = None
        if api_key:
            self.client = anthropic.Anthropic(api_key=api_key)
    
    def extract_with_regex(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        """Try to extract identifiers using regex patterns"""
        invoice_number = None
        customer_number = None
        
        # Invoice number patterns: 09-XXXXXX or 09XXXXXX
        invoice_patterns = [
            r'09-(\d{6})',           # 09-123456
            r'09(\d{6})',            # 09123456
            r'INV\s*09-?(\d{6})',    # INV09-123456 or INV 09123456
            r'invoice\s*(?:number\s*)?09-?(\d{6})',  # invoice 09-123456
        ]
        
        for pattern in invoice_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                invoice_number = f"09-{match.group(1)}"
                break
        
        # Customer number patterns: 06-XXXXXXXX or 06XXXXXXXX
        customer_patterns = [
            r'06-(\d{8})',           # 06-12345678
            r'06(\d{8})',            # 0612345678
            r'cust(?:omer)?\s*(?:no|number|#)?\s*:?\s*06-?(\d{8})',  # customer number 06-12345678
        ]
        
        for pattern in customer_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                customer_number = f"06-{match.group(1)}"
                break
        
        return invoice_number, customer_number
    
    def extract_with_ai(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        """Use Claude to extract identifiers from messy text"""
        if not self.client:
            return None, None
        
        prompt = f"""Extract the invoice number and/or customer number from this payment comment.

Invoice numbers follow the format: 09-XXXXXX (where X is a digit). Sometimes written as 09XXXXXX without hyphen.
Customer numbers follow the format: 06-XXXXXXXX (where X is a digit). Sometimes written as 0600012345 without hyphen.

Payment comment: "{text}"

Respond in exactly this format (use null if not found):
INVOICE: <invoice_number or null>
CUSTOMER: <customer_number or null>

Examples:
- If you find invoice 09-001234, respond: INVOICE: 09-001234
- If you find customer 06-00012345, respond: CUSTOMER: 06-00012345
- Always include the hyphen in your response even if the source doesn't have it"""

        try:
            response = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=100,
                messages=[{"role": "user", "content": prompt}]
            )
            
            result_text = response.content[0].text
            
            invoice_number = None
            customer_number = None
            
            # Parse response
            for line in result_text.split('\n'):
                if line.startswith('INVOICE:'):
                    value = line.replace('INVOICE:', '').strip()
                    if value.lower() != 'null' and value != '':
                        invoice_number = value
                elif line.startswith('CUSTOMER:'):
                    value = line.replace('CUSTOMER:', '').strip()
                    if value.lower() != 'null' and value != '':
                        customer_number = value
            
            return invoice_number, customer_number
            
        except Exception as e:
            st.warning(f"AI extraction failed: {e}")
            return None, None
    
    def extract(self, text: str, use_ai: bool = True) -> Tuple[Optional[str], Optional[str]]:
        """Extract identifiers, trying regex first then AI if needed"""
        # First try regex
        invoice_number, customer_number = self.extract_with_regex(text)
        
        # If we found both, return
        if invoice_number and customer_number:
            return invoice_number, customer_number
        
        # If AI is enabled and we're missing identifiers, try AI
        if use_ai and self.client and (not invoice_number or not customer_number):
            ai_invoice, ai_customer = self.extract_with_ai(text)
            
            # Fill in missing values from AI
            if not invoice_number and ai_invoice:
                invoice_number = ai_invoice
            if not customer_number and ai_customer:
                customer_number = ai_customer
        
        return invoice_number, customer_number


class PaymentMatcher:
    """Match payments against SAP outstanding invoices"""
    
    def __init__(self, sap_df: pd.DataFrame):
        self.sap_df = sap_df
        
        # Create lookup dictionaries for fast matching
        self.invoice_lookup = {}
        self.customer_lookup = {}
        self.name_list = []
        
        for _, row in sap_df.iterrows():
            inv_num = str(row['Invoice number']).strip()
            cust_num = str(row['Customer number']).strip()
            cust_name = str(row['Customer name']).strip()
            
            self.invoice_lookup[inv_num] = row.to_dict()
            
            if cust_num not in self.customer_lookup:
                self.customer_lookup[cust_num] = []
            self.customer_lookup[cust_num].append(row.to_dict())
            
            self.name_list.append((cust_name, row.to_dict()))
    
    def match_by_invoice(self, invoice_number: str) -> Optional[Dict]:
        """Match by invoice number"""
        return self.invoice_lookup.get(invoice_number)
    
    def match_by_customer(self, customer_number: str) -> Optional[List[Dict]]:
        """Match by customer number - returns all invoices for that customer"""
        return self.customer_lookup.get(customer_number)
    
    def match_by_name(self, payer_name: str, threshold: int = 85) -> Optional[Tuple[Dict, int]]:
        """Fuzzy match by customer name"""
        if not payer_name or not self.name_list:
            return None
        
        names = [n[0] for n in self.name_list]
        result = process.extractOne(payer_name, names, scorer=fuzz.token_sort_ratio)
        
        if result and result[1] >= threshold:
            matched_name = result[0]
            # Find the corresponding record
            for name, record in self.name_list:
                if name == matched_name:
                    return (record, result[1])
        
        return None


def process_reconciliation(
    mt940_content: str,
    sap_df: pd.DataFrame,
    api_key: Optional[str] = None,
    use_ai: bool = True,
    progress_callback=None
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Main reconciliation process
    Returns: (matched_df, review_df, unmatched_df)
    """
    
    # Parse MT940
    parser = MT940Parser()
    transactions = parser.parse(mt940_content)
    
    if not transactions:
        st.error("No transactions found in MT940 file")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    
    # Initialize extractor and matcher
    extractor = IdentifierExtractor(api_key)
    matcher = PaymentMatcher(sap_df)
    
    matched = []
    review = []
    unmatched = []
    
    total = len(transactions)
    
    for i, txn in enumerate(transactions):
        if progress_callback:
            progress_callback((i + 1) / total)
        
        comment = txn.get('comment', '')
        amount = txn.get('amount', 0)
        date = txn.get('date', '')
        reference = txn.get('reference', '')
        
        # Step 1: Extract identifiers
        invoice_number, customer_number = extractor.extract(comment, use_ai=use_ai)
        
        match_result = None
        match_type = None
        confidence = None
        
        # Step 2: Try to match by invoice number
        if invoice_number:
            match_result = matcher.match_by_invoice(invoice_number)
            if match_result:
                match_type = 'invoice'
                confidence = 'high'
        
        # Step 3: If no invoice match, try customer number
        if not match_result and customer_number:
            customer_invoices = matcher.match_by_customer(customer_number)
            if customer_invoices:
                # If customer has multiple invoices, find best amount match
                for inv in customer_invoices:
                    if abs(float(inv['Outstanding amount']) - amount) < 0.01:
                        match_result = inv
                        match_type = 'customer_exact'
                        confidence = 'high'
                        break
                
                # If no exact match, take first invoice for that customer
                if not match_result:
                    match_result = customer_invoices[0]
                    match_type = 'customer_partial'
                    confidence = 'review'
        
        # Step 4: If still no match, try fuzzy name matching
        if not match_result:
            # Try to extract a name from the comment
            name_match = matcher.match_by_name(comment)
            if name_match:
                match_result = name_match[0]
                match_type = 'name_fuzzy'
                confidence = 'review'
        
        # Build result record
        result_record = {
            'Payment Date': date,
            'Payment Amount': amount,
            'Payment Reference': reference,
            'Payment Comment': comment[:100] + '...' if len(comment) > 100 else comment,
            'Extracted Invoice': invoice_number or '',
            'Extracted Customer': customer_number or '',
            'Match Type': match_type or 'none',
        }
        
        if match_result:
            result_record.update({
                'Customer number': match_result['Customer number'],
                'Invoice number': match_result['Invoice number'],
                'Outstanding amount': match_result['Outstanding amount'],
                'Customer name': match_result['Customer name'],
            })
            
            if confidence == 'high':
                matched.append(result_record)
            else:
                review.append(result_record)
        else:
            result_record.update({
                'Customer number': '',
                'Invoice number': '',
                'Outstanding amount': '',
                'Customer name': '',
            })
            unmatched.append(result_record)
    
    return (
        pd.DataFrame(matched) if matched else pd.DataFrame(),
        pd.DataFrame(review) if review else pd.DataFrame(),
        pd.DataFrame(unmatched) if unmatched else pd.DataFrame()
    )


def create_sap_import_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Create CSV in SAP import format"""
    if df.empty:
        return pd.DataFrame(columns=['Customer number', 'Invoice number', 'Outstanding amount', 'Customer name'])
    
    return df[['Customer number', 'Invoice number', 'Payment Amount', 'Customer name']].rename(
        columns={'Payment Amount': 'Outstanding amount'}
    )


# Main App
def main():
    st.title("💰 Payment Reconciliation Tool")
    st.markdown("Match MT940 bank transactions against SAP outstanding invoices")
    
    # Sidebar for settings
    with st.sidebar:
        st.header("⚙️ Settings")
        
        api_key = st.text_input(
            "Claude API Key (optional)",
            type="password",
            help="Enter your Anthropic API key for AI-powered extraction. Without it, only regex matching will be used."
        )
        
        use_ai = st.checkbox(
            "Use AI extraction",
            value=True,
            disabled=not api_key,
            help="Use Claude to extract invoice/customer numbers from messy comments"
        )
        
        fuzzy_threshold = st.slider(
            "Name match threshold",
            min_value=70,
            max_value=100,
            value=85,
            help="Minimum similarity score for fuzzy name matching"
        )
        
        st.markdown("---")
        st.markdown("""
        **How it works:**
        1. Upload your MT940 bank file
        2. Upload your SAP outstanding invoices CSV
        3. Click "Match Payments"
        4. Download the results
        """)
    
    # Main content
    col1, col2 = st.columns(2)
    
    with col1:
        st.subheader("📁 MT940 Bank File")
        mt940_file = st.file_uploader(
            "Upload MT940 file",
            type=['mt940', 'sta', 'txt'],
            help="Your bank statement in MT940 format"
        )
        
        if mt940_file:
            st.success(f"✓ Uploaded: {mt940_file.name}")
    
    with col2:
        st.subheader("📁 SAP Outstanding Invoices")
        sap_file = st.file_uploader(
            "Upload SAP CSV",
            type=['csv'],
            help="CSV with columns: Customer number, Invoice number, Outstanding amount, Customer name"
        )
        
        if sap_file:
            st.success(f"✓ Uploaded: {sap_file.name}")
    
    # Process button
    st.markdown("---")
    
    if st.button("🔍 Match Payments", type="primary", disabled=not (mt940_file and sap_file)):
        with st.spinner("Processing..."):
            # Read files
            mt940_content = mt940_file.read().decode('utf-8', errors='ignore')
            sap_df = pd.read_csv(sap_file)
            
            # Validate SAP columns
            required_cols = ['Customer number', 'Invoice number', 'Outstanding amount', 'Customer name']
            missing_cols = [c for c in required_cols if c not in sap_df.columns]
            
            if missing_cols:
                st.error(f"SAP CSV missing required columns: {missing_cols}")
                st.info(f"Expected columns: {required_cols}")
                return
            
            # Progress bar
            progress_bar = st.progress(0)
            
            def update_progress(value):
                progress_bar.progress(value)
            
            # Run reconciliation
            matched_df, review_df, unmatched_df = process_reconciliation(
                mt940_content,
                sap_df,
                api_key=api_key if use_ai else None,
                use_ai=use_ai,
                progress_callback=update_progress
            )
            
            progress_bar.progress(1.0)
            
            # Store results in session state
            st.session_state['matched'] = matched_df
            st.session_state['review'] = review_df
            st.session_state['unmatched'] = unmatched_df
            st.session_state['processed'] = True
    
    # Display results
    if st.session_state.get('processed'):
        matched_df = st.session_state['matched']
        review_df = st.session_state['review']
        unmatched_df = st.session_state['unmatched']
        
        st.markdown("---")
        st.header("📊 Results")
        
        # Summary metrics
        col1, col2, col3 = st.columns(3)
        
        with col1:
            st.metric(
                "✅ Matched (High Confidence)",
                len(matched_df),
                help="Direct invoice or customer number match"
            )
        
        with col2:
            st.metric(
                "⚠️ Needs Review",
                len(review_df),
                help="Fuzzy name match or partial customer match"
            )
        
        with col3:
            st.metric(
                "❌ Unmatched",
                len(unmatched_df),
                help="No match found - requires manual review"
            )
        
        # Download buttons
        st.subheader("📥 Download Results")
        
        col1, col2, col3 = st.columns(3)
        
        with col1:
            if not matched_df.empty:
                sap_import = create_sap_import_csv(matched_df)
                csv = sap_import.to_csv(index=False)
                st.download_button(
                    "⬇️ Download Matched (SAP Format)",
                    csv,
                    "matched_payments.csv",
                    "text/csv",
                    help="Ready to import into SAP"
                )
            else:
                st.info("No matched payments")
        
        with col2:
            if not review_df.empty:
                csv = review_df.to_csv(index=False)
                st.download_button(
                    "⬇️ Download Review",
                    csv,
                    "review_payments.csv",
                    "text/csv",
                    help="Payments that need manual verification"
                )
            else:
                st.info("No payments to review")
        
        with col3:
            if not unmatched_df.empty:
                csv = unmatched_df.to_csv(index=False)
                st.download_button(
                    "⬇️ Download Unmatched",
                    csv,
                    "unmatched_payments.csv",
                    "text/csv",
                    help="Payments with no match found"
                )
            else:
                st.info("No unmatched payments")
        
        # Preview tables
        st.markdown("---")
        
        tab1, tab2, tab3 = st.tabs(["✅ Matched", "⚠️ Needs Review", "❌ Unmatched"])
        
        with tab1:
            if not matched_df.empty:
                st.dataframe(matched_df, use_container_width=True)
            else:
                st.info("No matched payments")
        
        with tab2:
            if not review_df.empty:
                st.dataframe(review_df, use_container_width=True)
            else:
                st.info("No payments to review")
        
        with tab3:
            if not unmatched_df.empty:
                st.dataframe(unmatched_df, use_container_width=True)
            else:
                st.info("No unmatched payments")


if __name__ == "__main__":
    main()

import pdfplumber
import pandas as pd
import re
import json

# --- 1. PRECISE BUCKETS (Based on your X-Mapper Output) ---
# Zones: Date(0-50), Narr(50-285), Chq(285-355), Val(355-410), Wd(410-480), Dep(480-550), Bal(550+)
COL_BUCKETS = {
    "Date": (0, 50),               # Very tight: Date column only (0-50)
    "Narration": (50, 285),        # Start at 50 to avoid overlap
    "Chq/Ref No": (285, 355),
    "Value Dt": (355, 410),
    "Withdrawal Amt": (410, 480),
    "Deposit Amt": (480, 550),
    "Closing Balance": (550, 1000)
}

# Date pattern: DD/MM/YY or DD-MM-YY
date_pattern = re.compile(r'^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$')

def is_date_text(text):
    """Check if text is a valid date."""
    return bool(date_pattern.match(text.strip()))

def get_bucket(x_val, text, is_row_start=False):
    """
    Assign bucket based on X position and text content.
    If text looks like a date and we're at row start, force it to Date bucket.
    """
    # If we're at the start of a row and text is a date, it's definitely Date
    if is_row_start and is_date_text(text):
        return "Date"
    
    # Otherwise use position-based bucketing
    for col_name, (x_min, x_max) in COL_BUCKETS.items():
        if x_min <= x_val < x_max:
            return col_name
    return "Narration"

date_pattern_search = re.compile(r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}')

all_rows_data = []

print("Extracting with 'Improved' Bucket Strategy...")
print("=" * 90)

with pdfplumber.open("input/hdfc-demo.pdf") as pdf:
    for i, page in enumerate(pdf.pages):
        words = page.extract_words()
        header_bottom = 0  # Track where header ends
        
        # Smart Header Finder - find the actual header row position
        # Look for "Date" in first column (x < 100)
        for word in words:
            if "Date" in word['text'] and word['x0'] < 100 and word['top'] < 280:
                header_bottom = word['top'] + 15  # Header is ~15px tall
                break
        
        # If no header found, look for first date transaction (starts with digit at left)
        if header_bottom == 0:
            # Pages 2+ don't have header row, transactions start lower
            # Find first transaction by looking for date pattern
            for word in words:
                if word['x0'] < 80 and len(word['text']) <= 8 and '/' in word['text']:
                    # Found first transaction, set crop just before it
                    header_bottom = word['top'] - 5
                    break
        
        # If still no header, use a conservative default
        if header_bottom == 0:
            header_bottom = 210  # Pages without header start transactions around here
        
        # Filter words to table area (AFTER header, not at header)
        table_words = [w for w in words if w['top'] >= header_bottom and w['top'] < (page.height - 50)]
        
        # Sort by Y (Top), then X (Left)
        table_words.sort(key=lambda x: (x['top'], x['x0']))
        
        # Group into rows (Tolerance 10px)
        current_row_y = -1
        rows = []
        current_row_words = []
        
        for word in table_words:
            if current_row_y == -1 or (word['top'] - current_row_y) > 10:
                if current_row_words:
                    rows.append(current_row_words)
                current_row_words = [word]
                current_row_y = word['top']
            else:
                current_row_words.append(word)
        if current_row_words:
            rows.append(current_row_words)
            
        # Bucketing with smart date/narration separation
        for row_idx, row_words in enumerate(rows):
            row_data = {col: [] for col in COL_BUCKETS.keys()}
            
            for word_idx, word in enumerate(row_words):
                text = word['text'].strip()
                # First word in row? Check if it's a date
                is_first_word = (word_idx == 0)
                bucket = get_bucket(word['x0'], text, is_first_word)
                row_data[bucket].append(text)
            
            # Create clean row
            clean_row = {k: " ".join(v).strip() for k, v in row_data.items()}
            all_rows_data.append(clean_row)

print(f"[OK] Extracted {len(all_rows_data)} raw rows from PDF")

# --- 2. CLEANING & MERGING (IMPROVED) ---
print("\n[2] Cleaning and merging continuation rows...")

def clean_amount(value):
    """Clean amount strings."""
    if not value or value in ['', 'nan']:
        return ''
    return value.strip()

def clean_narration(narr_str):
    """Clean narration: remove excessive spaces, limit length."""
    if not narr_str:
        return ''
    narr_str = re.sub(r'\s+', ' ', narr_str).strip()
    return narr_str[:120]  # Limit to 120 chars for readability

final_data = []
current_txn = None
merged_count = 0

# Debug: Show first few rows to understand date format
print("\n[DEBUG] Sample extracted rows:")
for i, row in enumerate(all_rows_data[:5]):
    print(f"  Row {i}: Date='{row['Date']}' | Narration='{row['Narration'][:30]}...'")

for row in all_rows_data:
    # Skip completely empty rows
    if not any(row.values()):
        continue
        
    date_val = row["Date"].strip()
    narr_val = row["Narration"].strip()
    chq_val = row["Chq/Ref No"].strip()
    
    # Filter ONLY obvious header rows (has "Date" in date field OR full header indicators)
    if date_val == "Date" or date_val == "Date " or (narr_val == "Narration" and chq_val == "Chq/Ref No"):
        continue
    
    # Filter rows with header keywords ONLY if they don't have transaction data
    if (narr_val in ["HDFC", "Branch", "Statement", "Account", "Page No"] and 
        not row["Withdrawal Amt"].strip() and not row["Deposit Amt"].strip()):
        continue

    # Check if this is a date (with or without formatting)
    is_new_transaction = is_date_text(date_val)
    
    # If date detection didn't work, try regex search as fallback
    if not is_new_transaction and date_val:
        is_new_transaction = bool(re.search(r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}', date_val))
    
    # NEW TRANSACTION (Date Found)
    if is_new_transaction:
        # Save previous transaction
        if current_txn:
            final_data.append(current_txn)
        
        # Start new transaction
        current_txn = row.copy()
        current_txn["Narration"] = clean_narration(narr_val)
        
    # CONTINUATION ROW (No Date, but has data)
    elif current_txn and (narr_val or row["Chq/Ref No"] or row["Withdrawal Amt"] or 
                          row["Deposit Amt"] or row["Closing Balance"]):
        merged_count += 1
        
        # 1. Merge Narration (continuation lines)
        if narr_val:
            current_txn["Narration"] = clean_narration(
                current_txn["Narration"] + " " + narr_val
            )
        
        # 2. Capture missing amounts from continuation rows
        for col in ["Withdrawal Amt", "Deposit Amt", "Closing Balance"]:
            money_val = clean_amount(row[col])
            if money_val and not current_txn[col]:
                current_txn[col] = money_val
        
        # 3. Capture Chq/Ref if missing
        if row["Chq/Ref No"] and not current_txn["Chq/Ref No"]:
            current_txn["Chq/Ref No"] = row["Chq/Ref No"]
        
        # 4. Capture Value Dt if missing
        if row["Value Dt"] and not current_txn["Value Dt"]:
            current_txn["Value Dt"] = row["Value Dt"]

# Append last transaction
if current_txn:
    final_data.append(current_txn)

print(f"[OK] Merged {merged_count} continuation rows")
print(f"[OK] Created {len(final_data)} complete transactions")

# --- 3. CLASSIFY TRANSACTION TYPES (IMPROVED) ---
print("\n[3] Classifying transaction types...")

def classify_transaction_type(narration, withdrawal_amt='', deposit_amt=''):
    """Classify transaction type based on narration and amount direction."""
    narration_upper = narration.upper()
    
    # Check if it's a withdrawal (outgoing) or deposit (incoming)
    is_withdrawal = bool(withdrawal_amt and withdrawal_amt.strip())
    is_deposit = bool(deposit_amt and deposit_amt.strip())
    
    # NEFT/RTGS (Both directions)
    if 'NEFTCR' in narration_upper or 'NEFT' in narration_upper or 'RTGS' in narration_upper:
        if is_withdrawal:
            return 'NEFT/RTGS DEBIT'
        return 'NEFT/RTGS CREDIT'
    
    # IMPS
    elif 'IMPS' in narration_upper:
        return 'IMPS DEBIT' if is_withdrawal else 'IMPS CREDIT'
    
    # UPI
    elif 'UPI' in narration_upper:
        return 'UPI DEBIT' if is_withdrawal else 'UPI CREDIT'
    
    # CHEQUE
    elif 'CHQ' in narration_upper or 'CHEQUE' in narration_upper or 'CHQDEP' in narration_upper:
        return 'CHEQUE DEPOSIT'
    
    # CASH
    elif 'CASH' in narration_upper:
        return 'CASH WITHDRAWAL' if is_withdrawal else 'CASH DEPOSIT'
    
    # Wire Transfer
    elif 'WIRE' in narration_upper or 'SWIFT' in narration_upper:
        return 'WIRE TRANSFER'
    
    # ATM Withdrawal
    elif 'ATM' in narration_upper:
        return 'ATM WITHDRAWAL'
    
    # Direct Transfer
    elif 'TRANSFER' in narration_upper:
        return 'BANK TRANSFER'
    
    # Interest & Credits
    elif 'INTEREST' in narration_upper or ('CREDIT' in narration_upper and not is_withdrawal):
        return 'INTEREST/CREDIT'
    
    # Charges & Fees
    elif 'CHARGE' in narration_upper or 'FEE' in narration_upper or 'DEBIT' in narration_upper:
        return 'FEES/CHARGES'
    
    # Bills & Payments
    elif 'BILL' in narration_upper or 'PAYMENT' in narration_upper:
        return 'BILL PAYMENT'
    
    # PAN/TDS
    elif 'TDS' in narration_upper or 'PAN' in narration_upper:
        return 'TAX/TDS'
    
    # Salary/Income
    elif 'SALARY' in narration_upper or 'PAYROLL' in narration_upper:
        return 'SALARY/INCOME'
    
    # Unknown
    else:
        return 'OTHER'

# Classify each transaction
for txn in final_data:
    txn['Transaction_Type'] = classify_transaction_type(
        txn['Narration'],
        txn.get('Withdrawal Amt', ''),
        txn.get('Deposit Amt', '')
    )

# Count transaction types
from collections import Counter
transaction_types = Counter([txn['Transaction_Type'] for txn in final_data])

print("\n[TRANSACTION TYPES SUMMARY]:")
print("-" * 90)
for idx, (txn_type, count) in enumerate(sorted(transaction_types.items(), key=lambda x: x[1], reverse=True), 1):
    percentage = (count / len(final_data)) * 100
    print(f"{idx}. {txn_type:<25} : {count:>3} transactions ({percentage:>5.1f}%)")

# Extract RTGS-specific info for RTGS/NEFT transactions
def extract_rtgs_info(narration):
    """Extract RTGS Reference, Bank Code, and Beneficiary details."""
    rtgs_pattern = r'RTGS|NEFTCR|NEFT'
    if re.search(rtgs_pattern, narration, re.IGNORECASE):
        # Try to extract RTGS reference number (format: xxxxx123456789)
        ref_match = re.search(r'([A-Z0-9]{15,20})', narration)
        rtgs_ref = ref_match.group(1) if ref_match else ''
        
        # Extract bank code (usually after dash like -XXXX0000000)
        bank_match = re.search(r'-([A-Z]+[0-9]+)', narration)
        bank_code = bank_match.group(1) if bank_match else ''
        
        return {
            'is_rtgs': True,
            'rtgs_ref': rtgs_ref,
            'bank_code': bank_code
        }
    return {'is_rtgs': False, 'rtgs_ref': '', 'bank_code': ''}

# Add RTGS info to each transaction
for txn in final_data:
    rtgs_info = extract_rtgs_info(txn['Narration'])
    txn['Is_RTGS'] = rtgs_info['is_rtgs']
    txn['RTGS_Ref'] = rtgs_info['rtgs_ref']
    txn['Bank_Code'] = rtgs_info['bank_code']

rtgs_transactions = [txn for txn in final_data if txn['Is_RTGS']]
print(f"\n[OK] Found {len(rtgs_transactions)} RTGS/NEFT transactions")

# --- 4. SAMPLE TRANSACTIONS BY TYPE ---
print("\n[SAMPLE TRANSACTIONS BY TYPE]:")
print("-" * 90)

for txn_type in sorted(transaction_types.keys()):
    sample = next((t for t in final_data if t['Transaction_Type'] == txn_type), None)
    if sample:
        print(f"\n• {txn_type}:")
        print(f"  Date: {sample['Date']}")
        print(f"  Narration: {sample['Narration'][:70]}...")
        if sample.get('Withdrawal Amt'):
            print(f"  Withdrawal: {sample['Withdrawal Amt']}")
        if sample.get('Deposit Amt'):
            print(f"  Deposit: {sample['Deposit Amt']}")

# --- 4B. WITHDRAWAL TRANSACTIONS ---
print("\n[WITHDRAWAL TRANSACTIONS]:")
print("-" * 90)

withdrawal_transactions = [t for t in final_data if t.get('Withdrawal Amt') and t['Withdrawal Amt'].strip()]

if withdrawal_transactions:
    print(f"\nTotal Withdrawal Entries: {len(withdrawal_transactions)}")
    print("-" * 90)
    for idx, txn in enumerate(withdrawal_transactions, 1):
        print(f"\n{idx}. Date: {txn['Date']}")
        print(f"   Type: {txn['Transaction_Type']}")
        print(f"   Withdrawal Amount: {txn['Withdrawal Amt']}")
        print(f"   Narration: {txn['Narration'][:80]}...")
        if txn.get('Chq/Ref No'):
            print(f"   Ref/Chq No: {txn['Chq/Ref No']}")
else:
    print("\nNo withdrawal transactions found!")

# --- 5. EXPORT AND FORMAT ---
print("\n[5] Formatting and exporting...")

df = pd.DataFrame(final_data)

# Clean up columns
for col in df.columns:
    if col not in ['Is_RTGS', 'Transaction_Type']:  # Don't convert boolean columns or categorical
        df[col] = df[col].astype(str).str.replace(r'\n', ' ', regex=True).str.strip()
        df[col] = df[col].replace(['', 'nan', 'None'], '')

# Keep original PDF sequence (do NOT sort by date)
# Data is already in the correct order as extracted from the PDF

# Format amounts
for col in ['Withdrawal Amt', 'Deposit Amt', 'Closing Balance']:
    def format_amount_col(x):
        if not x or x == '' or x == 'nan':
            return ''
        try:
            # Remove commas and convert to float
            val = float(str(x).replace(',', ''))
            return f"{val:,.2f}"
        except (ValueError, AttributeError):
            return ''  # Skip non-numeric values
    
    df[col] = df[col].apply(format_amount_col)

if not df.empty:
    print(f"\n==========================================================================================")
    print(f"[SUCCESS] Extracted {len(df)} transactions from PDF")
    print(f"[RTGS] Found {len(rtgs_transactions)} RTGS/NEFT transactions ({len(rtgs_transactions)/len(df)*100:.1f}%)")
    print(f"==========================================================================================")
    
    print("\n[DATA] PREVIEW (First 10 rows):")
    print("-" * 90)
    print(df[["Date", "Narration", "Withdrawal Amt", "Deposit Amt"]].head(10).to_string(index=False))
    
    # Display column stats
    print(f"\n[STATS] Column Statistics:")
    for col in ["Date", "Narration", "Chq/Ref No", "Value Dt", "Withdrawal Amt", "Deposit Amt", "Closing Balance", "Is_RTGS"]:
        if col in df.columns:
            if col == "Is_RTGS":
                rtgs_count = df[col].sum() if df[col].dtype == bool else (df[col] == True).sum()
                print(f"  • {col:<20}: {rtgs_count:>4} RTGS transactions")
            else:
                non_empty = df[col].astype(str).str.strip().ne('').sum()
                percentage = (non_empty / len(df) * 100) if len(df) > 0 else 0
                print(f"  • {col:<20}: {non_empty:>4} filled ({percentage:>5.1f}%)")
    
    # --- 6. EXPORT OPTIONS MENU ---
    print("\n" + "=" * 90)
    print("\n[EXPORT] Choose your export format(s):")
    print("-" * 90)
    print("1. CSV only")
    print("2. JSON only")
    print("3. Both CSV and JSON")
    print("4. Skip export")
    print("-" * 90)
    
    while True:
        choice = input("\nEnter your choice (1-4): ").strip()
        if choice in ['1', '2', '3', '4']:
            break
        print("Invalid choice. Please enter 1, 2, 3, or 4.")
    
    # Save to CSV
    if choice in ['1', '3']:
        df.to_csv("output/hdfc_complete_fixed.csv", index=False)
        print(f"\n[OK] Saved to 'output/hdfc_complete_fixed.csv' ({len(df)} rows)")
        
        # Save RTGS transactions separately
        if rtgs_transactions:
            rtgs_df = df[df['Is_RTGS'] == True]
            rtgs_df.to_csv("output/hdfc_rtgs_transactions.csv", index=False)
            print(f"[OK] Saved RTGS transactions to 'output/hdfc_rtgs_transactions.csv' ({len(rtgs_df)} rows)")
            
            print("\n[RTGS DETAILS] (All RTGS Transactions):")
            print("-" * 90)
            print(rtgs_df[["Date", "RTGS_Ref", "Bank_Code", "Narration"]].head(20).to_string(index=False))
    
    # Save to JSON
    if choice in ['2', '3']:
        # Full data as JSON
        json_data = df.to_dict(orient='records')
        with open('output/hdfc_complete_fixed.json', 'w') as f:
            json.dump(json_data, f, indent=2)
        print(f"\n[OK] Saved to 'output/hdfc_complete_fixed.json' ({len(json_data)} records)")
        
        # RTGS transactions as JSON
        if rtgs_transactions:
            rtgs_df = df[df['Is_RTGS'] == True]
            rtgs_json = rtgs_df.to_dict(orient='records')
            with open('output/hdfc_rtgs_transactions.json', 'w') as f:
                json.dump(rtgs_json, f, indent=2)
            print(f"[OK] Saved RTGS transactions to 'output/hdfc_rtgs_transactions.json' ({len(rtgs_json)} records)")
    
    if choice == '4':
        print("\n[INFO] Export skipped. No files saved.")
    
    print("\n" + "=" * 90)
else:
    print("[ERROR] No data found.")

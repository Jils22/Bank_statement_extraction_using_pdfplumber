import pdfplumber
import pandas as pd
import re
import json

# --- 1. PRECISE BUCKETS (For ICICI Bank Statement) ---
# Real Column Positions (from analysis):
# Date: X=86.7 (0-150)
# Description: X=173.3 (150-360)
# Amount: X=368.1 (360-430)
# Type (DR/CR): X=433.0 (430-500)

COL_BUCKETS = {
    "Date": (0, 150),               # Date column (DD-MM-YYYY)
    "Narration": (150, 360),        # Transaction description
    "Amount": (360, 430),           # Amount (absolute value)
    "Type": (430, 500),             # DR (Debit) or CR (Credit)
    "Balance": (500, 1000)          # Closing balance (if present)
}

# Date pattern: DD-MM-YYYY (ICICI format)
date_pattern = re.compile(r'^\d{1,2}-\d{1,2}-\d{4}$')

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

# Helper to detect DR/CR indicators
def is_dr_cr(text):
    """Check if text is a DR or CR indicator."""
    return text.upper() in ['DR', 'CR']

all_rows_data = []

print("ICICI Bank Statement Analyzer (IMPROVED)")
print("=" * 90)
print("Extracting with Bucket Strategy (DD-MM-YYYY format with DR/CR)...")
print("=" * 90)

with pdfplumber.open("input/icici.pdf") as pdf:
    for page_num, page in enumerate(pdf.pages):
        words = page.extract_words()
        header_bottom = 0  # Track where header ends
        
        # Smart Header Finder - find the actual header row position
        # Look for "Date" in first column (x < 100)
        for word in words:
            if "Date" in word['text'] and word['x0'] < 100 and word['top'] < 280:
                header_bottom = word['top'] + 15  # Header is ~15px tall
                break
        
        # If no header found, look for first date transaction (DD-MM-YYYY format)
        if header_bottom == 0:
            for word in words:
                if word['x0'] < 100 and is_date_text(word['text']):
                    header_bottom = word['top'] - 5
                    break
        
        # If still no header, use a conservative default
        if header_bottom == 0:
            header_bottom = 270
        
        # Filter words to table area (AFTER header, not at header)
        table_words = [w for w in words if w['top'] >= header_bottom and w['top'] < (page.height - 50)]
        
        # Sort by Y (Top), then X (Left)
        table_words.sort(key=lambda x: (x['top'], x['x0']))
        
        # Group into rows (Tolerance 8px for ICICI)
        current_row_y = -1
        rows = []
        current_row_words = []
        
        for word in table_words:
            if current_row_y == -1 or (word['top'] - current_row_y) > 8:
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
print("\n[2] Cleaning and merging continuation rows (handling DR/CR amounts)...")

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
    print(f"  Row {i}: Date='{row['Date']}' | Narration='{row['Narration'][:30]}...' | Type='{row['Type']}'")

for row in all_rows_data:
    # Skip completely empty rows
    if not any(row.values()):
        continue
        
    date_val = row["Date"].strip()
    narr_val = row["Narration"].strip()
    amt_val = row["Amount"].strip()
    type_val = row["Type"].strip()
    
    # Filter ONLY obvious header rows
    if date_val == "Date" or narr_val == "Description" or type_val == "Type":
        continue
    
    # Filter footer notes
    if (narr_val in ["ICICI", "Branch", "Statement", "Account", "Page No", "This is"] and 
        not amt_val.strip()):
        continue

    # Check if this is a date (DD-MM-YYYY format)
    is_new_transaction = is_date_text(date_val)
    
    # NEW TRANSACTION (Date Found)
    if is_new_transaction:
        # Save previous transaction
        if current_txn:
            final_data.append(current_txn)
        
        # Start new transaction
        current_txn = row.copy()
        current_txn["Narration"] = clean_narration(narr_val)
        # Initialize direction field
        current_txn["Direction"] = type_val.upper() if type_val else ""
        
    # CONTINUATION ROW (No Date, but has data)
    elif current_txn and (narr_val or amt_val or type_val):
        merged_count += 1
        
        # 1. Merge Narration (continuation lines)
        if narr_val:
            current_txn["Narration"] = clean_narration(
                current_txn["Narration"] + " " + narr_val
            )
        
        # 2. Capture missing amount from continuation rows
        if amt_val and not current_txn["Amount"]:
            current_txn["Amount"] = amt_val
        
        # 3. Capture Type (DR/CR) if missing
        if type_val and not current_txn["Direction"]:
            current_txn["Direction"] = type_val.upper()

# Append last transaction
if current_txn:
    final_data.append(current_txn)

print(f"[OK] Merged {merged_count} continuation rows")
print(f"[OK] Created {len(final_data)} complete transactions")

# --- 3. CLASSIFY TRANSACTION TYPES ---
print("\n[3] Classifying transaction types (using DR/CR direction)...")

def classify_transaction_type(narration, direction='', amount=''):
    """Classify transaction type based on narration, direction (DR/CR) and amount."""
    narration_upper = narration.upper()
    is_debit = direction == 'DR'
    is_credit = direction == 'CR'
    
    # NEFT/RTGS
    if 'NEFT' in narration_upper or 'RTGS' in narration_upper:
        return 'NEFT/RTGS DEBIT' if is_debit else 'NEFT/RTGS CREDIT'
    
    # IMPS
    elif 'IMPS' in narration_upper:
        return 'IMPS DEBIT' if is_debit else 'IMPS CREDIT'
    
    # UPI
    elif 'UPI' in narration_upper:
        return 'UPI DEBIT' if is_debit else 'UPI CREDIT'
    
    # CHEQUE
    elif 'CHQ' in narration_upper or 'CHEQUE' in narration_upper:
        return 'CHEQUE DEPOSIT'
    
    # CASH
    elif 'CASH' in narration_upper:
        return 'CASH WITHDRAWAL' if is_debit else 'CASH DEPOSIT'
    
    # Sweep Transfer (common in ICICI)
    elif 'SWEEP' in narration_upper and 'TRF' in narration_upper:
        return 'SWEEP TRANSFER'
    
    # Interest
    elif 'INT' in narration_upper or 'INTEREST' in narration_upper:
        return 'INTEREST/CREDIT'
    
    # Charges & Fees
    elif 'CHARGE' in narration_upper or 'FEE' in narration_upper:
        return 'FEES/CHARGES'
    
    # Bills & Payments
    elif 'BILL' in narration_upper or 'PAYMENT' in narration_upper:
        return 'BILL PAYMENT'
    
    # TDS/TAX
    elif 'TDS' in narration_upper or 'TAX' in narration_upper:
        return 'TAX/TDS'
    
    else:
        return 'OTHER'

# Classify each transaction
for txn in final_data:
    txn['Transaction_Type'] = classify_transaction_type(
        txn['Narration'],
        txn.get('Direction', ''),
        txn.get('Amount', '')
    )

# Count transaction types
from collections import Counter
transaction_types = Counter([txn['Transaction_Type'] for txn in final_data])

print("\n[TRANSACTION TYPES SUMMARY]:")
print("-" * 90)
for idx, (txn_type, count) in enumerate(sorted(transaction_types.items(), key=lambda x: x[1], reverse=True), 1):
    percentage = (count / len(final_data)) * 100
    print(f"{idx}. {txn_type:<25} : {count:>3} transactions ({percentage:>5.1f}%)")

# --- 4. SAMPLE TRANSACTIONS BY TYPE ---
print("\n[SAMPLE TRANSACTIONS BY TYPE]:")
print("-" * 90)

for txn_type in sorted(transaction_types.keys()):
    sample = next((t for t in final_data if t['Transaction_Type'] == txn_type), None)
    if sample:
        print(f"\n• {txn_type}:")
        print(f"  Date: {sample['Date']}")
        print(f"  Narration: {sample['Narration'][:70]}...")
        print(f"  Direction (DR/CR): {sample.get('Direction', 'N/A')}")
        print(f"  Amount: {sample.get('Amount', 'N/A')}")

# --- 4B. DEBIT TRANSACTIONS (DR) ---
print("\n[DEBIT TRANSACTIONS (DR)]:")
print("-" * 90)

debit_transactions = [t for t in final_data if t.get('Direction') == 'DR']

if debit_transactions:
    print(f"\nTotal Debit Entries: {len(debit_transactions)}")
    print("-" * 90)
    for idx, txn in enumerate(debit_transactions[:20], 1):  # Show first 20
        print(f"\n{idx}. Date: {txn['Date']}")
        print(f"   Type: {txn['Transaction_Type']}")
        print(f"   Debit Amount (DR): {txn.get('Amount', 'N/A')}")
        print(f"   Narration: {txn['Narration'][:80]}...")
    
    if len(debit_transactions) > 20:
        print(f"\n... and {len(debit_transactions) - 20} more debit transactions")
else:
    print("\nNo debit transactions found!")

# --- 5. EXPORT AND FORMAT ---
print("\n[5] Formatting and exporting...")

df = pd.DataFrame(final_data)

# Clean up columns
for col in df.columns:
    if col not in ['Transaction_Type', 'Direction']:  # Don't convert these
        df[col] = df[col].astype(str).str.replace(r'\n', ' ', regex=True).str.strip()
        df[col] = df[col].replace(['', 'nan', 'None'], '')

# Keep original PDF sequence (do NOT sort by date)
# Data is already in the correct order as extracted from the PDF

# Format amounts (clean numeric values)
if 'Amount' in df.columns:
    def format_amount_col(x):
        if not x or x == '' or x == 'nan':
            return ''
        try:
            val = float(str(x).replace(',', ''))
            return f"{val:,.2f}"
        except (ValueError, AttributeError):
            return ''
    df['Amount'] = df['Amount'].apply(format_amount_col)

if not df.empty:
    print(f"\n==========================================================================================")
    print(f"[SUCCESS] Extracted {len(df)} transactions from PDF")
    debit_count = len([t for t in final_data if t.get('Direction') == 'DR'])
    credit_count = len([t for t in final_data if t.get('Direction') == 'CR'])
    print(f"[DIRECTIONS] Debits (DR): {debit_count} | Credits (CR): {credit_count}")
    print(f"==========================================================================================")
    
    print("\n[DATA] PREVIEW (First 10 rows):")
    print("-" * 90)
    print(df[["Date", "Narration", "Amount", "Direction", "Transaction_Type"]].head(10).to_string(index=False))
    
    # Display column stats
    print(f"\n[STATS] Column Statistics:")
    for col in ["Date", "Narration", "Amount", "Direction", "Balance", "Transaction_Type"]:
        if col in df.columns:
            if col == "Direction":
                dr_count = (df[col] == 'DR').sum()
                cr_count = (df[col] == 'CR').sum()
                print(f"  • {col:<20}: {dr_count:>3} DR, {cr_count:>3} CR")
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
        df.to_csv("output/icici_complete.csv", index=False)
        print(f"\n[OK] Saved to 'output/icici_complete.csv' ({len(df)} rows)")
        
        # Save Debit transactions separately
        if debit_transactions:
            debit_df = df[df['Direction'] == 'DR']
            debit_df.to_csv("output/icici_debit_transactions.csv", index=False)
            print(f"[OK] Saved Debit transactions to 'output/icici_debit_transactions.csv' ({len(debit_df)} rows)")
    
    # Save to JSON
    if choice in ['2', '3']:
        # Full data as JSON
        json_data = df.to_dict(orient='records')
        with open('output/icici_complete.json', 'w') as f:
            json.dump(json_data, f, indent=2)
        print(f"\n[OK] Saved to 'output/icici_complete.json' ({len(json_data)} records)")
        
        # Debit transactions as JSON
        if debit_transactions:
            debit_df = df[df['Direction'] == 'DR']
            debit_json = debit_df.to_dict(orient='records')
            with open('output/icici_debit_transactions.json', 'w') as f:
                json.dump(debit_json, f, indent=2)
            print(f"[OK] Saved Debit transactions to 'output/icici_debit_transactions.json' ({len(debit_json)} records)")
    
    if choice == '4':
        print("\n[INFO] Export skipped. No files saved.")
    
    print("\n" + "=" * 90)
else:
    print("[ERROR] No data found.")

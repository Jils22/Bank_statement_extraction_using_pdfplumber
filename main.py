import pdfplumber
import pandas as pd
import re
import json
import os
from pathlib import Path
from collections import Counter

# ==============================================================================
# CONFIGURATION & PATHS
# ==============================================================================
INPUT_FOLDER = "input"
OUTPUT_FOLDER = "output"

# Ensure folders exist
Path(INPUT_FOLDER).mkdir(exist_ok=True)
Path(OUTPUT_FOLDER).mkdir(exist_ok=True)

# ==============================================================================
# UTILITY FUNCTIONS (COMMON)
# ==============================================================================

def get_pdf_files():
    """List all PDF files in the input folder."""
    if not os.path.exists(INPUT_FOLDER):
        return []
    pdf_files = [f for f in os.listdir(INPUT_FOLDER) if f.lower().endswith('.pdf')]
    return sorted(pdf_files)

def display_menu():
    """Display main menu and get user choice."""
    print("\n" + "=" * 90)
    print("BANK STATEMENT PDF PROCESSOR - MAIN MENU")
    print("=" * 90)
    print("\nSelect Bank Format:")
    print("1. HDFC Bank Statement")
    print("2. ICICI Bank Statement")
    print("3. Indian Bank Statement")
    print("4. Exit")
    print("-" * 90)
    
    while True:
        choice = input("\nEnter your choice (1-4): ").strip()
        if choice in ['1', '2', '3', '4']:
            return choice
        print("Invalid choice. Please enter 1, 2, 3, or 4.")

def select_pdf_file():
    """Let user select a PDF file from input folder."""
    pdf_files = get_pdf_files()
    
    if not pdf_files:
        print("\n[ERROR] No PDF files found in 'input' folder!")
        return None
    
    print("\n[AVAILABLE PDF FILES]:")
    print("-" * 90)
    for idx, filename in enumerate(pdf_files, 1):
        file_size = os.path.getsize(os.path.join(INPUT_FOLDER, filename)) / (1024 * 1024)
        print(f"{idx}. {filename} ({file_size:.2f} MB)")
    
    while True:
        try:
            choice = int(input("\nSelect file number: ").strip())
            if 1 <= choice <= len(pdf_files):
                return pdf_files[choice - 1]
            print(f"Please enter a number between 1 and {len(pdf_files)}")
        except ValueError:
            print("Invalid input. Please enter a number.")

def select_export_format():
    """Display export format menu and get user choice."""
    print("\n" + "=" * 90)
    print("[EXPORT] Choose your export format(s):")
    print("-" * 90)
    print("1. CSV only")
    print("2. JSON only")
    print("3. Both CSV and JSON")
    print("4. Skip export")
    print("-" * 90)
    
    while True:
        choice = input("\nEnter your choice (1-4): ").strip()
        if choice in ['1', '2', '3', '4']:
            return choice
        print("Invalid choice. Please enter 1, 2, 3, or 4.")

# ==============================================================================
# HDFC BANK PROCESSOR
# ==============================================================================

class HDFCProcessor:
    """Process HDFC Bank Statement PDFs."""
    
    def __init__(self):
        self.COL_BUCKETS = {
            "Date": (0, 50),
            "Narration": (50, 285),
            "Chq/Ref No": (285, 355),
            "Value Dt": (355, 410),
            "Withdrawal Amt": (410, 480),
            "Deposit Amt": (480, 550),
            "Closing Balance": (550, 1000)
        }
        self.date_pattern = re.compile(r'^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$')
        self.all_rows_data = []
        self.final_data = []
    
    def is_date_text(self, text):
        """Check if text is a valid date."""
        return bool(self.date_pattern.match(text.strip()))
    
    def get_bucket(self, x_val, text, is_row_start=False):
        """Assign bucket based on X position and text content."""
        if is_row_start and self.is_date_text(text):
            return "Date"
        
        for col_name, (x_min, x_max) in self.COL_BUCKETS.items():
            if x_min <= x_val < x_max:
                return col_name
        return "Narration"
    
    def clean_amount(self, value):
        """Clean amount strings."""
        if not value or value in ['', 'nan']:
            return ''
        return value.strip()
    
    def clean_narration(self, narr_str):
        """Clean narration: remove excessive spaces, limit length."""
        if not narr_str:
            return ''
        narr_str = re.sub(r'\s+', ' ', narr_str).strip()
        return narr_str[:120]
    
    def extract(self, pdf_path):
        """Extract data from HDFC PDF."""
        print(f"\nExtracting HDFC format from: {pdf_path}")
        print("=" * 90)
        
        with pdfplumber.open(pdf_path) as pdf:
            for i, page in enumerate(pdf.pages):
                words = page.extract_words()
                header_bottom = 0
                
                # Find header position
                for word in words:
                    if "Date" in word['text'] and word['x0'] < 100 and word['top'] < 280:
                        header_bottom = word['top'] + 15
                        break
                
                if header_bottom == 0:
                    for word in words:
                        if word['x0'] < 80 and len(word['text']) <= 8 and '/' in word['text']:
                            header_bottom = word['top'] - 5
                            break
                
                if header_bottom == 0:
                    header_bottom = 210
                
                table_words = [w for w in words if w['top'] >= header_bottom and w['top'] < (page.height - 50)]
                table_words.sort(key=lambda x: (x['top'], x['x0']))
                
                # Group into rows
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
                
                # Bucketing
                for row_idx, row_words in enumerate(rows):
                    row_data = {col: [] for col in self.COL_BUCKETS.keys()}
                    
                    for word_idx, word in enumerate(row_words):
                        text = word['text'].strip()
                        is_first_word = (word_idx == 0)
                        bucket = self.get_bucket(word['x0'], text, is_first_word)
                        row_data[bucket].append(text)
                    
                    clean_row = {k: " ".join(v).strip() for k, v in row_data.items()}
                    self.all_rows_data.append(clean_row)
        
        print(f"[OK] Extracted {len(self.all_rows_data)} raw rows from PDF")
        self._clean_and_merge()
        self._classify_transactions()
    
    def _clean_and_merge(self):
        """Clean and merge continuation rows."""
        print("\n[2] Cleaning and merging continuation rows...")
        
        current_txn = None
        merged_count = 0
        
        for row in self.all_rows_data:
            if not any(row.values()):
                continue
            
            date_val = row["Date"].strip()
            narr_val = row["Narration"].strip()
            chq_val = row["Chq/Ref No"].strip()
            
            if date_val == "Date" or date_val == "Date " or (narr_val == "Narration" and chq_val == "Chq/Ref No"):
                continue
            
            if (narr_val in ["HDFC", "Branch", "Statement", "Account", "Page No"] and 
                not row["Withdrawal Amt"].strip() and not row["Deposit Amt"].strip()):
                continue
            
            is_new_transaction = self.is_date_text(date_val)
            
            if not is_new_transaction and date_val:
                is_new_transaction = bool(re.search(r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}', date_val))
            
            if is_new_transaction:
                if current_txn:
                    self.final_data.append(current_txn)
                current_txn = row.copy()
                current_txn["Narration"] = self.clean_narration(narr_val)
            
            elif current_txn and (narr_val or row["Chq/Ref No"] or row["Withdrawal Amt"] or 
                                  row["Deposit Amt"] or row["Closing Balance"]):
                merged_count += 1
                
                if narr_val:
                    current_txn["Narration"] = self.clean_narration(
                        current_txn["Narration"] + " " + narr_val
                    )
                
                for col in ["Withdrawal Amt", "Deposit Amt", "Closing Balance"]:
                    money_val = self.clean_amount(row[col])
                    if money_val and not current_txn[col]:
                        current_txn[col] = money_val
                
                if row["Chq/Ref No"] and not current_txn["Chq/Ref No"]:
                    current_txn["Chq/Ref No"] = row["Chq/Ref No"]
                
                if row["Value Dt"] and not current_txn["Value Dt"]:
                    current_txn["Value Dt"] = row["Value Dt"]
        
        if current_txn:
            self.final_data.append(current_txn)
        
        print(f"[OK] Merged {merged_count} continuation rows")
        print(f"[OK] Created {len(self.final_data)} complete transactions")
    
    def _classify_transactions(self):
        """Classify transaction types."""
        print("\n[3] Classifying transaction types...")
        
        def classify_transaction_type(narration, withdrawal_amt='', deposit_amt=''):
            narration_upper = narration.upper()
            is_withdrawal = bool(withdrawal_amt and withdrawal_amt.strip())
            is_deposit = bool(deposit_amt and deposit_amt.strip())
            
            if 'NEFTCR' in narration_upper or 'NEFT' in narration_upper or 'RTGS' in narration_upper:
                return 'NEFT/RTGS DEBIT' if is_withdrawal else 'NEFT/RTGS CREDIT'
            elif 'IMPS' in narration_upper:
                return 'IMPS DEBIT' if is_withdrawal else 'IMPS CREDIT'
            elif 'UPI' in narration_upper:
                return 'UPI DEBIT' if is_withdrawal else 'UPI CREDIT'
            elif 'CHQ' in narration_upper or 'CHEQUE' in narration_upper or 'CHQDEP' in narration_upper:
                return 'CHEQUE DEPOSIT'
            elif 'CASH' in narration_upper:
                return 'CASH WITHDRAWAL' if is_withdrawal else 'CASH DEPOSIT'
            elif 'WIRE' in narration_upper or 'SWIFT' in narration_upper:
                return 'WIRE TRANSFER'
            elif 'ATM' in narration_upper:
                return 'ATM WITHDRAWAL'
            elif 'TRANSFER' in narration_upper:
                return 'BANK TRANSFER'
            elif 'INTEREST' in narration_upper or ('CREDIT' in narration_upper and not is_withdrawal):
                return 'INTEREST/CREDIT'
            elif 'CHARGE' in narration_upper or 'FEE' in narration_upper or 'DEBIT' in narration_upper:
                return 'FEES/CHARGES'
            elif 'BILL' in narration_upper or 'PAYMENT' in narration_upper:
                return 'BILL PAYMENT'
            elif 'TDS' in narration_upper or 'PAN' in narration_upper:
                return 'TAX/TDS'
            elif 'SALARY' in narration_upper or 'PAYROLL' in narration_upper:
                return 'SALARY/INCOME'
            else:
                return 'OTHER'
        
        for txn in self.final_data:
            txn['Transaction_Type'] = classify_transaction_type(
                txn['Narration'],
                txn.get('Withdrawal Amt', ''),
                txn.get('Deposit Amt', '')
            )
        
        def extract_rtgs_info(narration):
            rtgs_pattern = r'RTGS|NEFTCR|NEFT'
            if re.search(rtgs_pattern, narration, re.IGNORECASE):
                ref_match = re.search(r'([A-Z0-9]{15,20})', narration)
                rtgs_ref = ref_match.group(1) if ref_match else ''
                bank_match = re.search(r'-([A-Z]+[0-9]+)', narration)
                bank_code = bank_match.group(1) if bank_match else ''
                return {'is_rtgs': True, 'rtgs_ref': rtgs_ref, 'bank_code': bank_code}
            return {'is_rtgs': False, 'rtgs_ref': '', 'bank_code': ''}
        
        for txn in self.final_data:
            rtgs_info = extract_rtgs_info(txn['Narration'])
            txn['Is_RTGS'] = rtgs_info['is_rtgs']
            txn['RTGS_Ref'] = rtgs_info['rtgs_ref']
            txn['Bank_Code'] = rtgs_info['bank_code']
        
        transaction_types = Counter([txn['Transaction_Type'] for txn in self.final_data])
        print("\n[TRANSACTION TYPES SUMMARY]:")
        print("-" * 90)
        for idx, (txn_type, count) in enumerate(sorted(transaction_types.items(), key=lambda x: x[1], reverse=True), 1):
            percentage = (count / len(self.final_data)) * 100
            print(f"{idx}. {txn_type:<25} : {count:>3} transactions ({percentage:>5.1f}%)")
    
    def export(self, filename_base, export_format='3'):
        """Export to CSV and/or JSON."""
        print("\n[5] Formatting and exporting...")
        
        df = pd.DataFrame(self.final_data)
        
        for col in df.columns:
            if col not in ['Is_RTGS', 'Transaction_Type']:
                df[col] = df[col].astype(str).str.replace(r'\n', ' ', regex=True).str.strip()
                df[col] = df[col].replace(['', 'nan', 'None'], '')
        
        for col in ['Withdrawal Amt', 'Deposit Amt', 'Closing Balance']:
            def format_amount_col(x):
                if not x or x == '' or x == 'nan':
                    return ''
                try:
                    val = float(str(x).replace(',', ''))
                    return f"{val:,.2f}"
                except (ValueError, AttributeError):
                    return ''
            df[col] = df[col].apply(format_amount_col)
        
        if not df.empty:
            print(f"\n==========================================================================================")
            print(f"[SUCCESS] Extracted {len(df)} transactions from PDF")
            rtgs_transactions = [txn for txn in self.final_data if txn['Is_RTGS']]
            print(f"[RTGS] Found {len(rtgs_transactions)} RTGS/NEFT transactions ({len(rtgs_transactions)/len(df)*100:.1f}%)")
            print(f"==========================================================================================")
            
            print("\n[DATA] PREVIEW (First 10 rows):")
            print("-" * 90)
            print(df[["Date", "Narration", "Withdrawal Amt", "Deposit Amt"]].head(10).to_string(index=False))
            
            # Export CSV
            if export_format in ['1', '3']:
                csv_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_complete.csv")
                df.to_csv(csv_path, index=False)
                print(f"\n[OK] Saved to '{csv_path}' ({len(df)} rows)")
                
                # Export RTGS CSV
                if rtgs_transactions:
                    rtgs_df = df[df['Is_RTGS'] == True]
                    rtgs_csv_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_rtgs.csv")
                    rtgs_df.to_csv(rtgs_csv_path, index=False)
                    print(f"[OK] Saved RTGS transactions to '{rtgs_csv_path}' ({len(rtgs_df)} rows)")
            
            # Export JSON
            if export_format in ['2', '3']:
                json_data = df.to_dict(orient='records')
                json_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_complete.json")
                with open(json_path, 'w') as f:
                    json.dump(json_data, f, indent=2)
                print(f"\n[OK] Saved to '{json_path}' ({len(json_data)} records)")
                
                # Export RTGS JSON
                if rtgs_transactions:
                    rtgs_df = df[df['Is_RTGS'] == True]
                    rtgs_json = rtgs_df.to_dict(orient='records')
                    rtgs_json_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_rtgs.json")
                    with open(rtgs_json_path, 'w') as f:
                        json.dump(rtgs_json, f, indent=2)
                    print(f"[OK] Saved RTGS transactions to '{rtgs_json_path}' ({len(rtgs_json)} records)")
            
            if export_format == '4':
                print("\n[INFO] Export skipped. No files saved.")
            
            print(f"\n==========================================================================================")

# ==============================================================================
# ICICI BANK PROCESSOR
# ==============================================================================

class ICICIProcessor:
    """Process ICICI Bank Statement PDFs."""
    
    def __init__(self):
        self.COL_BUCKETS = {
            "Date": (0, 150),
            "Narration": (150, 360),
            "Amount": (360, 430),
            "Type": (430, 500),
            "Balance": (500, 1000)
        }
        self.date_pattern = re.compile(r'^\d{1,2}-\d{1,2}-\d{4}$')
        self.all_rows_data = []
        self.final_data = []
    
    def is_date_text(self, text):
        """Check if text is a valid date."""
        return bool(self.date_pattern.match(text.strip()))
    
    def get_bucket(self, x_val, text, is_row_start=False):
        """Assign bucket based on X position and text content."""
        if is_row_start and self.is_date_text(text):
            return "Date"
        
        for col_name, (x_min, x_max) in self.COL_BUCKETS.items():
            if x_min <= x_val < x_max:
                return col_name
        return "Narration"
    
    def clean_amount(self, value):
        """Clean amount strings."""
        if not value or value in ['', 'nan']:
            return ''
        return value.strip()
    
    def clean_narration(self, narr_str):
        """Clean narration."""
        if not narr_str:
            return ''
        narr_str = re.sub(r'\s+', ' ', narr_str).strip()
        return narr_str[:120]
    
    def extract(self, pdf_path):
        """Extract data from ICICI PDF."""
        print(f"\nExtracting ICICI format from: {pdf_path}")
        print("=" * 90)
        
        with pdfplumber.open(pdf_path) as pdf:
            for page_num, page in enumerate(pdf.pages):
                words = page.extract_words()
                header_bottom = 0
                
                for word in words:
                    if "Date" in word['text'] and word['x0'] < 100 and word['top'] < 280:
                        header_bottom = word['top'] + 15
                        break
                
                if header_bottom == 0:
                    for word in words:
                        if word['x0'] < 100 and self.is_date_text(word['text']):
                            header_bottom = word['top'] - 5
                            break
                
                if header_bottom == 0:
                    header_bottom = 270
                
                table_words = [w for w in words if w['top'] >= header_bottom and w['top'] < (page.height - 50)]
                table_words.sort(key=lambda x: (x['top'], x['x0']))
                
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
                
                for row_idx, row_words in enumerate(rows):
                    row_data = {col: [] for col in self.COL_BUCKETS.keys()}
                    
                    for word_idx, word in enumerate(row_words):
                        text = word['text'].strip()
                        is_first_word = (word_idx == 0)
                        bucket = self.get_bucket(word['x0'], text, is_first_word)
                        row_data[bucket].append(text)
                    
                    clean_row = {k: " ".join(v).strip() for k, v in row_data.items()}
                    self.all_rows_data.append(clean_row)
        
        print(f"[OK] Extracted {len(self.all_rows_data)} raw rows from PDF")
        self._clean_and_merge()
        self._classify_transactions()
    
    def _clean_and_merge(self):
        """Clean and merge continuation rows."""
        print("\n[2] Cleaning and merging continuation rows...")
        
        current_txn = None
        merged_count = 0
        
        for row in self.all_rows_data:
            if not any(row.values()):
                continue
            
            date_val = row["Date"].strip()
            narr_val = row["Narration"].strip()
            amt_val = row["Amount"].strip()
            type_val = row["Type"].strip()
            
            if date_val == "Date" or narr_val == "Description" or type_val == "Type":
                continue
            
            if (narr_val in ["ICICI", "Branch", "Statement", "Account", "Page No", "This is"] and 
                not amt_val.strip()):
                continue
            
            is_new_transaction = self.is_date_text(date_val)
            
            if is_new_transaction:
                if current_txn:
                    self.final_data.append(current_txn)
                current_txn = row.copy()
                current_txn["Narration"] = self.clean_narration(narr_val)
                current_txn["Direction"] = type_val.upper() if type_val else ""
            
            elif current_txn and (narr_val or amt_val or type_val):
                merged_count += 1
                
                if narr_val:
                    current_txn["Narration"] = self.clean_narration(
                        current_txn["Narration"] + " " + narr_val
                    )
                
                if amt_val and not current_txn["Amount"]:
                    current_txn["Amount"] = amt_val
                
                if type_val and not current_txn["Direction"]:
                    current_txn["Direction"] = type_val.upper()
        
        if current_txn:
            self.final_data.append(current_txn)
        
        print(f"[OK] Merged {merged_count} continuation rows")
        print(f"[OK] Created {len(self.final_data)} complete transactions")
    
    def _classify_transactions(self):
        """Classify transaction types."""
        print("\n[3] Classifying transaction types...")
        
        def classify_transaction_type(narration, direction='', amount=''):
            narration_upper = narration.upper()
            is_debit = direction == 'DR'
            is_credit = direction == 'CR'
            
            if 'NEFT' in narration_upper or 'RTGS' in narration_upper:
                return 'NEFT/RTGS DEBIT' if is_debit else 'NEFT/RTGS CREDIT'
            elif 'IMPS' in narration_upper:
                return 'IMPS DEBIT' if is_debit else 'IMPS CREDIT'
            elif 'UPI' in narration_upper:
                return 'UPI DEBIT' if is_debit else 'UPI CREDIT'
            elif 'CHQ' in narration_upper or 'CHEQUE' in narration_upper:
                return 'CHEQUE DEPOSIT'
            elif 'CASH' in narration_upper:
                return 'CASH WITHDRAWAL' if is_debit else 'CASH DEPOSIT'
            elif 'SWEEP' in narration_upper and 'TRF' in narration_upper:
                return 'SWEEP TRANSFER'
            elif 'INT' in narration_upper or 'INTEREST' in narration_upper:
                return 'INTEREST/CREDIT'
            elif 'CHARGE' in narration_upper or 'FEE' in narration_upper:
                return 'FEES/CHARGES'
            elif 'BILL' in narration_upper or 'PAYMENT' in narration_upper:
                return 'BILL PAYMENT'
            elif 'TDS' in narration_upper or 'TAX' in narration_upper:
                return 'TAX/TDS'
            else:
                return 'OTHER'
        
        for txn in self.final_data:
            txn['Transaction_Type'] = classify_transaction_type(
                txn['Narration'],
                txn.get('Direction', ''),
                txn.get('Amount', '')
            )
        
        transaction_types = Counter([txn['Transaction_Type'] for txn in self.final_data])
        print("\n[TRANSACTION TYPES SUMMARY]:")
        print("-" * 90)
        for idx, (txn_type, count) in enumerate(sorted(transaction_types.items(), key=lambda x: x[1], reverse=True), 1):
            percentage = (count / len(self.final_data)) * 100
            print(f"{idx}. {txn_type:<25} : {count:>3} transactions ({percentage:>5.1f}%)")
    
    def export(self, filename_base, export_format='3'):
        """Export to CSV and/or JSON."""
        print("\n[5] Formatting and exporting...")
        
        df = pd.DataFrame(self.final_data)
        
        for col in df.columns:
            if col not in ['Transaction_Type', 'Direction']:
                df[col] = df[col].astype(str).str.replace(r'\n', ' ', regex=True).str.strip()
                df[col] = df[col].replace(['', 'nan', 'None'], '')
        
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
            debit_count = len([t for t in self.final_data if t.get('Direction') == 'DR'])
            credit_count = len([t for t in self.final_data if t.get('Direction') == 'CR'])
            
            print(f"\n==========================================================================================")
            print(f"[SUCCESS] Extracted {len(df)} transactions from PDF")
            print(f"[DIRECTIONS] Debits (DR): {debit_count} | Credits (CR): {credit_count}")
            print(f"==========================================================================================")
            
            print("\n[DATA] PREVIEW (First 10 rows):")
            print("-" * 90)
            print(df[["Date", "Narration", "Amount", "Direction", "Transaction_Type"]].head(10).to_string(index=False))
            
            # Export CSV
            if export_format in ['1', '3']:
                csv_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_complete.csv")
                df.to_csv(csv_path, index=False)
                print(f"\n[OK] Saved to '{csv_path}' ({len(df)} rows)")
                
                # Export debit CSV
                debit_transactions = [t for t in self.final_data if t.get('Direction') == 'DR']
                if debit_transactions:
                    debit_df = df[df['Direction'] == 'DR']
                    debit_csv_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_debit.csv")
                    debit_df.to_csv(debit_csv_path, index=False)
                    print(f"[OK] Saved Debit transactions to '{debit_csv_path}' ({len(debit_df)} rows)")
            
            # Export JSON
            if export_format in ['2', '3']:
                json_data = df.to_dict(orient='records')
                json_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_complete.json")
                with open(json_path, 'w') as f:
                    json.dump(json_data, f, indent=2)
                print(f"\n[OK] Saved to '{json_path}' ({len(json_data)} records)")
                
                # Export debit JSON
                debit_transactions = [t for t in self.final_data if t.get('Direction') == 'DR']
                if debit_transactions:
                    debit_df = df[df['Direction'] == 'DR']
                    debit_json = debit_df.to_dict(orient='records')
                    debit_json_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_debit.json")
                    with open(debit_json_path, 'w') as f:
                        json.dump(debit_json, f, indent=2)
                    print(f"[OK] Saved Debit transactions to '{debit_json_path}' ({len(debit_json)} records)")
            
            if export_format == '4':
                print("\n[INFO] Export skipped. No files saved.")
            
            print(f"\n==========================================================================================")

# ==============================================================================
# INDIAN BANK PROCESSOR
# ==============================================================================

class IndianBankProcessor:
    """Process Indian Bank Statement PDFs."""
    
    def __init__(self):
        self.extracted_data = []
        self.final_transactions = []
        self.json_output = []
    
    def is_date(self, text):
        """Check if text matches date pattern."""
        return bool(re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", str(text)))
    
    def is_money(self, text):
        """Check if text looks like a monetary value."""
        clean = text.lower().replace(',', '').replace('cr', '').replace('dr', '').strip()
        if not clean:
            return False
        try:
            float(clean)
            return '.' in text or 'cr' in text.lower() or 'dr' in text.lower()
        except:
            return False
    
    def is_junk_row(self, row_obj):
        """Check if row is a footer, header, or summary line."""
        full_text = (row_obj["Date"] + " " + row_obj["Narration"] + " " + row_obj["ChqNo"]).lower()
        keywords = [
            "brought forward", "carried forward", "statement summary", "dr. count",
            "cr. count", "page no.", "opening balance", "closing balance", "total"
        ]
        for k in keywords:
            if k in full_text:
                return True
        return False
    
    def get_dynamic_thresholds(self, page):
        """Get dynamic column thresholds from page."""
        words = page.extract_words()
        debit_x, credit_x, balance_x = None, None, None
        
        for w in words:
            if w['top'] > 250:
                continue
            txt = w['text'].lower().strip()
            if txt == 'debit':
                debit_x = w['x0']
            elif txt == 'credit':
                credit_x = w['x0']
            elif txt == 'balance':
                balance_x = w['x0']
        
        split_dc = 440
        start_bal = 530
        
        if debit_x and credit_x:
            split_dc = (debit_x + credit_x) / 2 + 10
            print(f"[CALIBRATION] Split Debit/Credit at x={split_dc:.2f}")
        if credit_x and balance_x:
            start_bal = (credit_x + balance_x) / 2 + 10
        
        return split_dc, start_bal
    
    def extract(self, pdf_path):
        """Extract data from Indian Bank PDF."""
        print(f"\nExtracting Indian Bank format from: {pdf_path}")
        print("=" * 90)
        
        with pdfplumber.open(pdf_path) as pdf:
            if len(pdf.pages) > 0:
                SPLIT_DC, START_BAL = self.get_dynamic_thresholds(pdf.pages[0])
            else:
                SPLIT_DC, START_BAL = 440, 530
            
            for page in pdf.pages:
                words = page.extract_words()
                header_bottom = 0
                
                for w in words:
                    if 'date' in w['text'].lower() and w['top'] < 250:
                        header_bottom = max(header_bottom, w['bottom'] + 2)
                
                table_words = [w for w in words if w['top'] > header_bottom and w['top'] < page.height - 40]
                table_words.sort(key=lambda x: (x['top'], x['x0']))
                
                rows = []
                cur_row = []
                cur_y = None
                for w in table_words:
                    if cur_y is None or abs(w['top'] - cur_y) > 6:
                        if cur_row:
                            rows.append(cur_row)
                        cur_row = [w]
                        cur_y = w['top']
                    else:
                        cur_row.append(w)
                if cur_row:
                    rows.append(cur_row)
                
                for row_words in rows:
                    row_obj = {
                        "Date": "", "Narration": "", "ChqNo": "",
                        "Debit": "", "Credit": "", "Balance": ""
                    }
                    
                    for w in row_words:
                        text = w['text'].strip()
                        x = w['x0']
                        
                        if x < 80:
                            row_obj["Date"] += " " + text
                        elif x > START_BAL:
                            row_obj["Balance"] += text
                        elif self.is_money(text):
                            if x < SPLIT_DC:
                                row_obj["Debit"] = text
                            else:
                                row_obj["Credit"] = text
                        elif x > 310 and x < 390 and text.isdigit() and len(text) > 3:
                            row_obj["ChqNo"] = text
                        elif x >= 80 and x < START_BAL:
                            if not (x > 310 and re.search(r'\d', text)):
                                row_obj["Narration"] += " " + text
                    
                    if not self.is_junk_row(row_obj):
                        self.extracted_data.append(row_obj)
        
        print(f"[OK] Extracted {len(self.extracted_data)} raw rows from PDF")
        self._merge_and_process()
    
    def _merge_and_process(self):
        """Merge continuation rows and process."""
        print("\n[2] Merging continuation rows...")
        
        current_txn = None
        
        for r in self.extracted_data:
            date_val = r["Date"].strip()
            
            if self.is_date(date_val):
                if current_txn:
                    self.final_transactions.append(current_txn)
                current_txn = r.copy()
                current_txn["Narration"] = current_txn["Narration"].strip()
            
            elif current_txn:
                if r["Narration"].strip():
                    current_txn["Narration"] += " " + r["Narration"].strip()
                if r["Debit"] and not current_txn["Debit"]:
                    current_txn["Debit"] = r["Debit"]
                if r["Credit"] and not current_txn["Credit"]:
                    current_txn["Credit"] = r["Credit"]
                if r["Balance"] and not current_txn["Balance"]:
                    current_txn["Balance"] = r["Balance"]
                if r["ChqNo"] and not current_txn["ChqNo"]:
                    current_txn["ChqNo"] = r["ChqNo"]
        
        if current_txn:
            self.final_transactions.append(current_txn)
        
        print(f"[OK] Merged {len(self.final_transactions)} transactions")
        self._process_transactions()
    
    def _process_transactions(self):
        """Process and validate transactions."""
        print("\n[3] Processing transactions...")
        
        for txn in self.final_transactions:
            d_str = txn["Debit"].replace(',', '').strip()
            c_str = txn["Credit"].replace(',', '').strip()
            
            amount = 0.0
            txn_type = "NA"
            
            if d_str:
                try:
                    amount = float(d_str)
                    txn_type = "DR"
                except:
                    pass
            elif c_str:
                try:
                    amount = float(c_str)
                    txn_type = "CR"
                except:
                    pass
            
            if amount == 0.0 and not txn["Balance"].strip():
                continue
            
            record = {
                "date": txn["Date"].strip(),
                "narration": txn["Narration"].strip(),
                "cheque_no": txn["ChqNo"].strip(),
                "amount": amount,
                "type": txn_type,
                "balance": txn["Balance"].strip()
            }
            self.json_output.append(record)
        
        print(f"[OK] Processed {len(self.json_output)} valid transactions")
    
    def export(self, filename_base, export_format='3'):
        """Export to JSON and/or CSV."""
        print("\n[4] Exporting data...")
        
        if not self.json_output:
            print("[ERROR] No data to export!")
            return
        
        if export_format == '4':
            print("\n[INFO] Export skipped. No files saved.")
            return
        
        # Export JSON
        if export_format in ['2', '3']:
            json_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_data.json")
            with open(json_path, 'w', encoding='utf-8') as f:
                json.dump(self.json_output, f, indent=4)
            print(f"[OK] Saved to '{json_path}' ({len(self.json_output)} records)")
        
        # Export CSV
        if export_format in ['1', '3']:
            df = pd.DataFrame(self.json_output)
            csv_path = os.path.join(OUTPUT_FOLDER, f"{filename_base}_data.csv")
            df.to_csv(csv_path, index=False)
            print(f"[OK] Saved to '{csv_path}' ({len(df)} rows)")
        
        print(f"\n==========================================================================================")
        print(f"[SUCCESS] Extracted {len(self.json_output)} valid transactions")
        print(f"==========================================================================================")

# ==============================================================================
# MAIN PROGRAM
# ==============================================================================

def main():
    """Main entry point."""
    while True:
        choice = display_menu()
        
        if choice == '4':
            print("\n[INFO] Exiting. Goodbye!")
            break
        
        pdf_file = select_pdf_file()
        if not pdf_file:
            continue
        
        export_format = select_export_format()
        if export_format == '4':
            print("\n[INFO] Export skipped for this file.")
            print("\n" + "-" * 90)
            again = input("\nProcess another file? (yes/no): ").strip().lower()
            if again not in ['yes', 'y']:
                print("\n[INFO] Exiting. Goodbye!")
                break
            continue
        
        pdf_path = os.path.join(INPUT_FOLDER, pdf_file)
        filename_base = os.path.splitext(pdf_file)[0]
        
        try:
            if choice == '1':
                processor = HDFCProcessor()
                processor.extract(pdf_path)
                processor.export(filename_base, export_format)
            
            elif choice == '2':
                processor = ICICIProcessor()
                processor.extract(pdf_path)
                processor.export(filename_base, export_format)
            
            elif choice == '3':
                processor = IndianBankProcessor()
                processor.extract(pdf_path)
                processor.export(filename_base, export_format)
            
            print("\n[SUCCESS] Processing complete!")
        
        except Exception as e:
            print(f"\n[ERROR] An error occurred: {str(e)}")
            import traceback
            traceback.print_exc()
        
        # Ask to process another file
        print("\n" + "-" * 90)
        again = input("\nProcess another file? (yes/no): ").strip().lower()
        if again not in ['yes', 'y']:
            print("\n[INFO] Exiting. Goodbye!")
            break

if __name__ == "__main__":
    main()

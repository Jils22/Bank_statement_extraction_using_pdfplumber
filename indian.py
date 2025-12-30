import pdfplumber
import pandas as pd
import re
import json

# ==============================================================================
# 1. CONFIGURATION & PATTERNS
# ==============================================================================

def is_date(text):
    """Returns True if text matches date pattern (DD/MM/YY)."""
    return bool(re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", str(text)))

def is_money(text):
    """Returns True if text looks like a monetary value."""
    clean = text.lower().replace(',', '').replace('cr', '').replace('dr', '').strip()
    if not clean: return False
    try:
        float(clean)
        return '.' in text or 'cr' in text.lower() or 'dr' in text.lower()
    except:
        return False

def is_junk_row(row_obj):
    """
    Checks if the row is actually a footer, header, or summary line 
    instead of a real transaction.
    """
    # Combine all text in the row to check for keywords
    full_text = (row_obj["Date"] + " " + row_obj["Narration"] + " " + row_obj["ChqNo"]).lower()
    
    keywords = [
        "brought forward", 
        "carried forward", 
        "statement summary", 
        "dr. count", 
        "cr. count", 
        "page no.", 
        "opening balance", 
        "closing balance",
        "total"
    ]
    
    for k in keywords:
        if k in full_text:
            return True
    return False

def get_dynamic_thresholds(page):
    """Scans for header positions to calibrate column split points."""
    words = page.extract_words()
    debit_x, credit_x, balance_x = None, None, None
    
    for w in words:
        if w['top'] > 250: continue
        txt = w['text'].lower().strip()
        if txt == 'debit': debit_x = w['x0']
        elif txt == 'credit': credit_x = w['x0']
        elif txt == 'balance': balance_x = w['x0']
            
    # Defaults (Calibrated for standard Indian Bank PDF)
    split_dc = 440
    start_bal = 530
    
    if debit_x and credit_x:
        split_dc = (debit_x + credit_x) / 2 + 10
        print(f"[CALIBRATION] Split Debit/Credit at x={split_dc:.2f}")
    if credit_x and balance_x:
        start_bal = (credit_x + balance_x) / 2 + 10
        
    return split_dc, start_bal

# ==============================================================================
# 2. PDF EXTRACTION PIPELINE
# ==============================================================================
print("Starting Filtered Extraction...")
extracted_data = []

with pdfplumber.open('input/IndianBank.pdf') as pdf:
    # Calibrate on first page
    if len(pdf.pages) > 0:
        SPLIT_DC, START_BAL = get_dynamic_thresholds(pdf.pages[0])
    else:
        SPLIT_DC, START_BAL = 440, 530

    for page in pdf.pages:
        words = page.extract_words()
        
        # 1. Locate Header (Start reading after 'Date')
        header_bottom = 0
        for w in words:
            if 'date' in w['text'].lower() and w['top'] < 250:
                header_bottom = max(header_bottom, w['bottom'] + 2)
        
        # 2. Filter Table Words
        table_words = [w for w in words if w['top'] > header_bottom and w['top'] < page.height - 40]
        table_words.sort(key=lambda x: (x['top'], x['x0']))

        # 3. Build Rows
        rows = []
        cur_row = []
        cur_y = None
        for w in table_words:
            if cur_y is None or abs(w['top'] - cur_y) > 6:
                if cur_row: rows.append(cur_row)
                cur_row = [w]
                cur_y = w['top']
            else:
                cur_row.append(w)
        if cur_row: rows.append(cur_row)

        # 4. Map Words to Columns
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
                elif is_money(text):
                    if x < SPLIT_DC:
                        row_obj["Debit"] = text
                    else:
                        row_obj["Credit"] = text
                elif x > 310 and x < 390 and text.isdigit() and len(text) > 3:
                     row_obj["ChqNo"] = text
                elif x >= 80 and x < START_BAL:
                    # Avoid grabbing duplicate amounts in narration
                    if not (x > 310 and re.search(r'\d', text)):
                        row_obj["Narration"] += " " + text

            # --- VITAL FIX: IGNORE SUMMARY ROWS ---
            if not is_junk_row(row_obj):
                extracted_data.append(row_obj)

# ==============================================================================
# 3. MERGING & JSON OUTPUT
# ==============================================================================
final_transactions = []
current_txn = None

for r in extracted_data:
    date_val = r["Date"].strip()
    
    # CASE 1: New Transaction (Has Date)
    if is_date(date_val):
        if current_txn: final_transactions.append(current_txn)
        current_txn = r.copy()
        current_txn["Narration"] = current_txn["Narration"].strip()
    
    # CASE 2: Continuation (No Date)
    elif current_txn:
        # Append content to previous transaction
        if r["Narration"].strip():
            current_txn["Narration"] += " " + r["Narration"].strip()
        # Capture amounts that flowed to the next line
        if r["Debit"] and not current_txn["Debit"]: current_txn["Debit"] = r["Debit"]
        if r["Credit"] and not current_txn["Credit"]: current_txn["Credit"] = r["Credit"]
        if r["Balance"] and not current_txn["Balance"]: current_txn["Balance"] = r["Balance"]
        if r["ChqNo"] and not current_txn["ChqNo"]: current_txn["ChqNo"] = r["ChqNo"]

if current_txn: final_transactions.append(current_txn)

# Clean and Export
json_output = []

for txn in final_transactions:
    # 1. Parse Amounts
    d_str = txn["Debit"].replace(',', '').strip()
    c_str = txn["Credit"].replace(',', '').strip()
    
    amount = 0.0
    txn_type = "NA"
    
    if d_str:
        try:
            amount = float(d_str)
            txn_type = "DR"
        except: pass
    elif c_str:
        try:
            amount = float(c_str)
            txn_type = "CR"
        except: pass
        
    # 2. Safety Check: If no amount and no balance, likely garbage
    if amount == 0.0 and not txn["Balance"].strip():
        continue

    # 3. Build Record
    record = {
        "date": txn["Date"].strip(),
        "narration": txn["Narration"].strip(),
        "cheque_no": txn["ChqNo"].strip(),
        "amount": amount,
        "type": txn_type,
        "balance": txn["Balance"].strip()
    }
    json_output.append(record)

# Print & Save
print(json.dumps(json_output, indent=4))

with open('output/indian_bank_data.json', 'w', encoding='utf-8') as f:
    json.dump(json_output, f, indent=4)

print(f"\n[SUCCESS] Extracted {len(json_output)} valid transactions.")
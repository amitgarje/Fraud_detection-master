import os
import pandas as pd
import numpy as np
import joblib
from flask import Flask, request, jsonify
from flask_cors import CORS
import pickle
from datetime import datetime, timedelta
import math
import re

app = Flask(__name__)
CORS(app)

MODEL_PATH = "fraud_model.pkl"
FEATURES_PATH = "features.pkl"

# City Coordinates for Impossible Travel (Lat, Lon)
CITY_COORDS = {
    'MUMBAI': (19.0760, 72.8777), 'BOMBAY': (19.0760, 72.8777), 'BOM': (19.0760, 72.8777),
    'DELHI': (28.6139, 77.2090), 'DEL': (28.6139, 77.2090), 'NEW DELHI': (28.6139, 77.2090),
    'BENGALURU': (12.9716, 77.5946), 'BANGALORE': (12.9716, 77.5946), 'BLR': (12.9716, 77.5946),
    'CHENNAI': (13.0827, 80.2707), 'MADRAS': (13.0827, 80.2707), 'MAA': (13.0827, 80.2707),
    'HYDERABAD': (17.3850, 78.4867), 'HYD': (17.3850, 78.4867),
    'PUNE': (18.5204, 73.8567), 'PNQ': (18.5204, 73.8567),
    'KOLKATA': (22.5726, 88.3639), 'CALCUTTA': (22.5726, 88.3639), 'CCU': (22.5726, 88.3639),
    'JAIPUR': (26.9124, 75.7873), 'JAI': (26.9124, 75.7873),
    'AHMEDABAD': (23.0225, 72.5714), 'AMD': (23.0225, 72.5714),
    'LUCKNOW': (26.8467, 80.9462), 'LKO': (26.8467, 80.9462),
    'SINGAPORE': (1.3521, 103.8198), 'BANGKOK': (13.7563, 100.5018),
    'NEW YORK': (40.7128, -74.0060), 'LONDON': (51.5074, -0.1278),
}

# City name normalization map
CITY_ALIASES = {
    'MUMBAI': 'MUMBAI', 'BOMBAY': 'MUMBAI', 'BOM': 'MUMBAI', 'MUMB': 'MUMBAI',
    'DELHI': 'DELHI', 'DEL': 'DELHI', 'NEW DELHI': 'DELHI',
    'BENGALURU': 'BENGALURU', 'BANGALORE': 'BENGALURU', 'BLR': 'BENGALURU',
    'CHENNAI': 'CHENNAI', 'MADRAS': 'CHENNAI', 'MAA': 'CHENNAI',
    'HYDERABAD': 'HYDERABAD', 'HYD': 'HYDERABAD',
    'PUNE': 'PUNE', 'PNQ': 'PUNE',
    'KOLKATA': 'KOLKATA', 'CALCUTTA': 'KOLKATA', 'CCU': 'KOLKATA',
    'JAIPUR': 'JAIPUR', 'JAI': 'JAIPUR',
    'AHMEDABAD': 'AHMEDABAD', 'AMD': 'AHMEDABAD',
    'LUCKNOW': 'LUCKNOW', 'LKO': 'LUCKNOW',
}

def normalize_city(city_str):
    if pd.isna(city_str): return 'UNKNOWN'
    cleaned = re.sub(r'[^a-zA-Z\s]', '', str(city_str)).strip().upper()
    return CITY_ALIASES.get(cleaned, cleaned)

def haversine(coord1, coord2):
    R = 6371
    lat1, lon1 = math.radians(coord1[0]), math.radians(coord1[1])
    lat2, lon2 = math.radians(coord2[0]), math.radians(coord2[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

def clean_amount(val):
    if pd.isna(val) or val == "": return 0.0
    s = str(val).replace('₹', '').replace('INR', '').replace('Rs', '').replace(',', '').strip()
    try: return float(s)
    except: return 0.0

def is_valid_ip(ip_str):
    if pd.isna(ip_str) or str(ip_str).lower() in ['nan', 'n/a', 'not_an_ip', '']:
        return False
    parts = str(ip_str).split('.')
    if len(parts) != 4: return False
    for p in parts:
        try:
            n = int(p)
            if n < 0 or n > 255: return False
        except:
            return False
    return True

def parse_date(val):
    if pd.isna(val) or val == "": return pd.NaT
    # Handle numeric epoch timestamps
    if isinstance(val, (int, float)):
        try:
            if val > 1e12: val = val / 1000  # ms to seconds
            return pd.Timestamp(datetime.fromtimestamp(val))
        except: return pd.NaT
    val_str = str(val).strip()
    # Try common formats
    formats = [
        "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S",
        "%Y%m%d%H%M%S",
        "%d-%m-%Y %H:%M:%S", "%m-%d-%Y %H:%M:%S",
        "%B %d, %Y %I:%M %p", "%b %d, %Y %I:%M %p",
        "%d-%b-%Y", "%d-%m-%Y", "%m-%d-%Y",
        "%d-%m-%Y %H:%M", "%m-%d-%Y %H:%M",
    ]
    for fmt in formats:
        try: return pd.Timestamp(datetime.strptime(val_str, fmt))
        except: continue
    # Fallback
    try: return pd.Timestamp(pd.to_datetime(val_str))
    except: return pd.NaT


@app.route('/predict_batch', methods=['POST'])
def predict_batch():
    if 'file' not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    
    try:
        file = request.files['file']
        df = pd.read_csv(file)
        
        # Normalize column names
        df.columns = [c.lower().replace(" ", "_") for c in df.columns]
        
        # --- Amount ---
        if 'transaction_amount' in df.columns:
            df['clean_amount'] = df['transaction_amount'].apply(clean_amount)
        elif 'amount' in df.columns:
            df['clean_amount'] = df['amount'].apply(clean_amount)
        else:
            df['clean_amount'] = 0.0
        # Also check 'amt' column for fallback
        if 'amt' in df.columns:
            df['clean_amount'] = df.apply(
                lambda r: clean_amount(r['amt']) if r['clean_amount'] == 0 and pd.notna(r.get('amt')) else r['clean_amount'], axis=1
            )

        # --- Timestamp ---
        if 'transaction_timestamp' in df.columns:
            df['timestamp'] = df['transaction_timestamp'].apply(parse_date)
        elif 'time' in df.columns:
            df['timestamp'] = df['time'].apply(parse_date)
        else:
            df['timestamp'] = pd.Timestamp.now()

        # --- City Normalization ---
        city_normalizations = []
        if 'user_location' in df.columns:
            df['norm_user_loc'] = df['user_location'].apply(normalize_city)
        else:
            df['norm_user_loc'] = 'UNKNOWN'
        if 'merchant_location' in df.columns:
            df['norm_merchant_loc'] = df['merchant_location'].apply(normalize_city)
        else:
            df['norm_merchant_loc'] = 'UNKNOWN'

        # Sort by user and time
        df = df.sort_values(['user_id', 'timestamp']).reset_index(drop=True)

        # Pre-compute user stats
        user_stats = {}
        for uid, grp in df.groupby('user_id'):
            amounts = grp['clean_amount']
            user_stats[uid] = {'mean': amounts.mean(), 'std': amounts.std()}

        # Count missing and duplicates for metadata
        missing_count = int(df.isnull().sum().sum())
        dup_count = int(df.duplicated(subset=['transaction_id']).sum()) if 'transaction_id' in df.columns else 0

        results = []
        
        for idx, row in df.iterrows():
            risk_score = 10.0
            reasons = []
            flags = {
                'device_change': False, 'fast_txn': False, 'night_txn': False,
                'invalid_ip': False, 'geo_mismatch': False, 'is_duplicate': False,
                'amt_vs_avg': 1.0
            }
            uid = row['user_id']
            ts = row['timestamp']

            # --- 1. Impossible Travel ---
            if pd.notna(ts):
                prev = df[(df['user_id'] == uid) & (df.index < idx)]
                if not prev.empty:
                    last = prev.iloc[-1]
                    if pd.notna(last['timestamp']):
                        loc1 = last['norm_user_loc']
                        loc2 = row['norm_merchant_loc']
                        if loc1 != loc2 and loc1 in CITY_COORDS and loc2 in CITY_COORDS:
                            dist = haversine(CITY_COORDS[loc1], CITY_COORDS[loc2])
                            hours = (ts - last['timestamp']).total_seconds() / 3600.0
                            if 0 < hours < 24 and dist > 100:
                                speed = dist / hours
                                if speed > 900:
                                    risk_score += 40
                                    reasons.append(f"Impossible Travel ({speed:.0f} km/h)")
                                    flags['fast_txn'] = True

            # --- 2. Location Mismatch (distance-proportional) ---
            if row['norm_user_loc'] != row['norm_merchant_loc'] and row['norm_user_loc'] != 'UNKNOWN' and row['norm_merchant_loc'] != 'UNKNOWN':
                if not flags['fast_txn']:  # Don't double-count with impossible travel
                    loc_a = row['norm_user_loc']
                    loc_b = row['norm_merchant_loc']
                    if loc_a in CITY_COORDS and loc_b in CITY_COORDS:
                        geo_dist = haversine(CITY_COORDS[loc_a], CITY_COORDS[loc_b])
                        if geo_dist > 1000:
                            risk_score += 20
                        elif geo_dist > 500:
                            risk_score += 15
                        else:
                            risk_score += 10
                    else:
                        risk_score += 15  # Unknown city pair
                flags['geo_mismatch'] = True
                reasons.append("Location mismatch")

            # --- 3. Device Swapping ---
            if pd.notna(ts):
                prev_devices = df[(df['user_id'] == uid) & (df.index < idx)]['device_id'].dropna().unique()
                current_dev = str(row.get('device_id', ''))
                if len(prev_devices) > 0 and current_dev and current_dev not in prev_devices:
                    # New device found
                    avg = user_stats.get(uid, {}).get('mean', 0)
                    if avg > 0 and row['clean_amount'] > avg * 2:
                        risk_score += 35
                        reasons.append("New device + high amount")
                    else:
                        risk_score += 10
                        reasons.append("New device detected")
                    flags['device_change'] = True

            # --- 4. Night Transaction ---
            if pd.notna(ts):
                hour = ts.hour
                if 0 <= hour < 6:
                    risk_score += 10
                    reasons.append("Night-time transaction")
                    flags['night_txn'] = True

            # --- 5. Invalid IP ---
            ip = row.get('ip_address', '')
            if not is_valid_ip(ip):
                risk_score += 15
                reasons.append("Invalid/suspicious IP")
                flags['invalid_ip'] = True

            # --- 6. Amount vs Average ---
            avg = user_stats.get(uid, {}).get('mean', 0)
            if avg > 0:
                ratio = row['clean_amount'] / avg
                flags['amt_vs_avg'] = round(ratio, 2)
                if ratio > 3:
                    risk_score += 25
                    reasons.append("Amount 3x+ above average")
                elif ratio > 2:
                    risk_score += 15
                    reasons.append("Amount 2x above average")
                elif ratio > 1.5:
                    risk_score += 5
                    reasons.append("Amount above average")

            # --- 7. High-balance wipeout ---
            bal = clean_amount(row.get('account_balance', 0))
            if bal > 0 and row['clean_amount'] > bal * 0.8:
                risk_score += 20
                reasons.append("Balance wipeout risk")

            # --- 8. Card Testing (frequency check) ---
            if pd.notna(ts):
                window_start = ts - timedelta(minutes=30)
                recent = df[(df['user_id'] == uid) & (df['timestamp'] >= window_start) & (df['timestamp'] <= ts)]
                if len(recent) > 3:
                    if row['clean_amount'] < (avg * 0.2) and avg > 0:
                        risk_score += 25
                        reasons.append("Card testing pattern")
                        flags['fast_txn'] = True

            # --- 9. Very high amount ---
            if row['clean_amount'] > 100000:
                risk_score += 30
                reasons.append("Extremely high amount")
            elif row['clean_amount'] > 10000:
                risk_score += 8
                reasons.append("High value transaction")

            # --- 10. High-risk merchant category ---
            cat = str(row.get('merchant_category', '')).lower()
            if cat in ['electronics', 'luxury', 'travel']:
                risk_score += 5
                reasons.append("High-risk category")

            # Cap
            risk_score = min(round(risk_score, 2), 100.0)
            is_fraud = risk_score >= 40

            results.append({
                'transaction id': row.get('transaction_id', f'TXN-{idx}'),
                'user id': uid,
                'final_amount': row['clean_amount'],
                'risk_score': risk_score,
                'fraud': is_fraud,
                'reasons': ', '.join(reasons) if reasons else 'Secure transaction',
                'hour': ts.hour if pd.notna(ts) else 0,
                'device_change': flags['device_change'],
                'fast_txn': flags['fast_txn'],
                'night_txn': flags['night_txn'],
                'invalid_ip': flags['invalid_ip'],
                'geo_mismatch': flags['geo_mismatch'],
                'is_duplicate': flags['is_duplicate'],
                'amt_vs_avg': flags['amt_vs_avg'],
                'txn_sequence': idx + 1,
            })

        # Build metadata
        metadata = {
            'quality_audit': {
                'missing_values': missing_count,
                'duplicates': dup_count,
            },
            'city_normalization': list(set(
                [f"{r['user_location']} → {normalize_city(r['user_location'])}" 
                 for _, r in df.iterrows() if 'user_location' in df.columns and str(r.get('user_location','')).upper() != normalize_city(r.get('user_location',''))]
            ))[:20]
        }

        return jsonify({
            'results': results,
            'metadata': metadata
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route('/predict', methods=['POST'])
def predict():
    data = request.json
    amount = clean_amount(data.get('amount', data.get('final_amount', 0)))
    risk_score = 15.0
    reasons = []

    if amount > 100000:
        risk_score += 60
        reasons.append("Extreme high value")
    elif amount > 10000:
        risk_score += 25
        reasons.append("High value")
    
    if data.get('night_txn') or data.get('isNightTime'):
        risk_score += 15
        reasons.append("Night transaction")
    if data.get('device_change') or data.get('isNewDevice'):
        risk_score += 20
        reasons.append("New device")

    risk_score = min(risk_score, 100)

    return jsonify({
        "risk_score": risk_score,
        "fraud": risk_score > 50,
        "is_fraud": risk_score > 50,
        "reasons": ', '.join(reasons) if reasons else "Safe"
    })


if __name__ == '__main__':
    app.run(debug=True, port=5000)
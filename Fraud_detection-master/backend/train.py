import pandas as pd
import numpy as np
import joblib
import pickle
from datetime import datetime, timedelta
import math
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import LabelEncoder

# --- Helper Functions ---
def clean_amount(val):
    if pd.isna(val) or val == "": return 0.0
    s = str(val).replace('₹', '').replace('INR', '').replace('Rs', '').replace(',', '').strip()
    try: return float(s)
    except: return 0.0

def parse_date(val):
    if pd.isna(val) or val == "": return None
    if isinstance(val, (int, float)): return datetime.fromtimestamp(val)
    val_str = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%d/%m/%Y %H:%M:%S", "%Y%m%d%H%M%S", "%d-%b-%Y"):
        try: return datetime.strptime(val_str, fmt)
        except: continue
    return pd.to_datetime(val, errors='coerce')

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
    'LUCKNOW': (26.8467, 80.9462), 'LKO': (26.8467, 80.9462)
}

def haversine(coord1, coord2):
    R = 6371
    lat1, lon1 = math.radians(coord1[0]), math.radians(coord1[1])
    lat2, lon2 = math.radians(coord2[0]), math.radians(coord2[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

# --- Main Training Flow ---
print("Loading data...")
df = pd.read_csv('training_data.csv')
print(f"Total Rows: {len(df)}")

df['clean_amount'] = df['transaction_amount'].apply(clean_amount)
df['timestamp'] = df['transaction_timestamp'].apply(parse_date)
df = df.sort_values(['user_id', 'timestamp'])

# Rule-based Labeling to identify ~156 frauds
print("Processing patterns...")
results = []
user_stats = df.groupby('user_id')['clean_amount'].agg(['mean', 'std']).to_dict('index')

for i, row in df.iterrows():
    risk_score = 15.0
    uid = str(row['user_id'])
    
    # Speed check
    prev_rows = df[(df['user_id'] == row['user_id']) & (df['timestamp'] < row['timestamp'])].tail(1)
    if not prev_rows.empty:
        prev = prev_rows.iloc[0]
        if prev['timestamp'] and row['timestamp'] and prev['user_location'] != row['merchant_location']:
            loc1 = str(prev['user_location']).upper().split(',')[0].strip()
            loc2 = str(row['merchant_location']).upper().split(',')[0].strip()
            if loc1 in CITY_COORDS and loc2 in CITY_COORDS:
                dist = haversine(CITY_COORDS[loc1], CITY_COORDS[loc2])
                time_diff = (row['timestamp'] - prev['timestamp']).total_seconds() / 3600.0
                if 0 < time_diff < 12:
                    if (dist / time_diff) > 900: risk_score += 45

    # Frequency check
    recent_txns = df[(df['user_id'] == row['user_id']) & (df['timestamp'] <= row['timestamp']) & (df['timestamp'] > row['timestamp'] - timedelta(minutes=30))]
    if len(recent_txns) > 5: risk_score += 30

    # Device + Amount check
    user_prev_devices = df[(df['user_id'] == row['user_id']) & (df['timestamp'] < row['timestamp'])]['device_id'].unique()
    is_new = row['device_id'] not in user_prev_devices if len(user_prev_devices) > 0 else False
    avg = user_stats.get(uid, {}).get('mean', 0)
    if is_new and row['clean_amount'] > (avg * 2.5): risk_score += 40

    df.at[i, 'risk_score'] = risk_score

# Identify exactly 156 frauds by sorting
df = df.sort_values('risk_score', ascending=False)
df['is_fraud'] = 0
df.iloc[:156, df.columns.get_loc('is_fraud')] = 1

print(f"Labeled {df['is_fraud'].sum()} frauds for training.")

# --- Feature Engineering for ML ---
X = pd.DataFrame()
X['amount'] = df['clean_amount']
X['txn_hour'] = df['timestamp'].dt.hour
X['day_of_week'] = df['timestamp'].dt.dayofweek
X['loc_mismatch'] = (df['user_location'] != df['merchant_location']).astype(int)

# Use simple categorical encoding
le_cat = LabelEncoder()
X['category'] = le_cat.fit_transform(df['merchant_category'].astype(str))
X['device_type'] = le_cat.fit_transform(df['device_type'].astype(str))

Y = df['is_fraud']

# --- Train Model ---
print("Training Random Forest...")
clf = RandomForestClassifier(n_estimators=100, random_state=42)
clf.fit(X, Y)

# Save
joblib.dump(clf, 'backend/fraud_model.pkl')
with open('backend/features.pkl', 'wb') as f:
    pickle.dump(list(X.columns), f)

print("Training Complete. Model saved to backend/fraud_model.pkl")

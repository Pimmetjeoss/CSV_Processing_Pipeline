import pandas as pd
import numpy as np
import recordlinkage
from recordlinkage.preprocessing import clean
from supabase import create_client
from supabase.lib.client_options import ClientOptions
from dotenv import load_dotenv
import os
import logging

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

def load_all_records(client, table='Billionaires'):
    """Load ALL records from Supabase with proper pagination."""
    all_records = []
    offset = 0
    batch_size = 1000
    
    while True:
        result = client.table(table).select('*').range(offset, offset + batch_size - 1).execute()
        if not result.data:
            break
        all_records.extend(result.data)
        if len(result.data) < batch_size:
            break
        offset += batch_size
        
    logger.info(f"📊 Loaded {len(all_records)} existing records")
    return pd.DataFrame(all_records)

def fix_single_record(record):
    """Fix types for a single record."""
    fixed = {}
    for key, value in record.items():
        # Skip temporary columns
        if key.startswith('_') or key in ['name_clean', 'matched_to', 'match_score']:
            continue
            
        # Handle NaN/None values
        if pd.isna(value):
            fixed[key] = None
        # Fix bigint columns (Rank, Age)
        elif key in ['Rank', 'Age']:
            if value is not None and value != '':
                try:
                    fixed[key] = int(float(str(value)))
                except:
                    fixed[key] = None
            else:
                fixed[key] = None
        else:
            # Convert numpy types to Python types
            fixed[key] = str(value) if isinstance(value, (np.integer, np.floating)) else value
            
    return fixed

def fix_types_for_supabase(data):
    """Fix data types for Supabase."""
    if isinstance(data, dict):
        return fix_single_record(data)
    elif isinstance(data, list):
        return [fix_single_record(record) for record in data]
    else:
        return [fix_single_record(row) for row in data.to_dict('records')]

def robust_csv_loader(file_path):
    """Load CSV with robust parsing to handle formatting issues."""
    try:
        # First try normal parsing
        df = pd.read_csv(file_path)
        logger.info(f"📊 Standard CSV parsing: {len(df)} records")
        
        # Check if first row has parsing issues (Name is NaN but Rank has comma-separated data)
        if pd.isna(df.iloc[0]['Name']) and ',' in str(df.iloc[0]['Rank']):
            logger.warning("⚠️ Detected CSV parsing issues, trying alternative parsing...")
            
            # Try with different CSV parameters
            try:
                df = pd.read_csv(file_path, quotechar='"', skipinitialspace=True)
                if pd.isna(df.iloc[0]['Name']):
                    df = manual_csv_parse(file_path)
            except:
                df = manual_csv_parse(file_path)
                    
        return df
    except Exception as e:
        logger.error(f"CSV parsing failed: {e}")
        return manual_csv_parse(file_path)

def manual_csv_parse(file_path):
    """Manual CSV parsing for problematic files."""
    import csv
    import io
    
    records = []
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Fix the problematic first data line
    lines = content.split('\n')
    header = lines[0]
    
    # Parse each line
    for i, line in enumerate(lines[1:], 1):
        if not line.strip():
            continue
        
        line = line.strip()
        
        # Handle lines that are wrapped in outer quotes (the problematic case)
        if line.startswith('"') and line.endswith('"') and line.count('"') > 2:
            # Strip outer quotes and parse the inner content
            line = line[1:-1]
            # Handle escaped quotes
            line = line.replace('""', '"')
            
        # Use Python's CSV module with proper dialect
        try:
            reader = csv.reader([line], quotechar='"', delimiter=',')
            row = next(reader)
            
            # Create record dict
            header_cols = header.split(',')
            if len(row) >= len(header_cols):
                record = dict(zip(header_cols, row))
                records.append(record)
                
        except Exception as e:
            logger.warning(f"Failed to parse line {i}: {line[:50]}... Error: {e}")
    
    logger.info(f"📊 Manual CSV parsing: {len(records)} records")
    return pd.DataFrame(records)

def main():
    load_dotenv()
    
    # Load CSV with robust parsing
    df_new = robust_csv_loader(os.getenv('CSV_FILE', 'test.csv'))
    logger.info(f"📊 Successfully loaded {len(df_new)} records from CSV")
    
    # Clean
    df_new = df_new.map(lambda x: x.strip() if isinstance(x, str) else x)
    df_new = df_new.dropna(subset=['Name']).drop_duplicates(subset=['Name'])
    
    # Setup Supabase client with ClientOptions for service role
    service_key = os.getenv('SUPABASE_SERVICE_ROLE_KEY')
    if service_key:
        options = ClientOptions(auto_refresh_token=False, persist_session=False)
        client = create_client(os.getenv('SUPABASE_URL'), service_key, options=options)
    else:
        client = create_client(os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_KEY'))
    
    # Load existing records
    df_existing = load_all_records(client)
    
    if len(df_existing) == 0:
        # First import
        records = fix_types_for_supabase(df_new)
        client.table('Billionaires').upsert(records).execute()
        logger.info(f"✅ Inserted {len(df_new)} new records")
        return
    
    # Prepare for matching
    df_new['name_clean'] = clean(df_new['Name'])
    df_existing['name_clean'] = clean(df_existing['Name'])
    
    # Create index
    indexer = recordlinkage.Index()
    indexer.block('name_clean')
    if 'Country/Territory' in df_new.columns and 'Country/Territory' in df_existing.columns:
        indexer.add(recordlinkage.index.Block('Country/Territory'))
    
    candidate_pairs = indexer.index(df_new, df_existing)
    logger.info(f"🔍 Found {len(candidate_pairs)} candidate pairs")
    
    if len(candidate_pairs) == 0:
        records = fix_types_for_supabase(df_new)
        client.table('Billionaires').upsert(records).execute()
        logger.info(f"✅ Inserted {len(df_new)} new records (no duplicates)")
        return
    
    # Compare - INCLUDING SOURCE!
    compare = recordlinkage.Compare()
    compare.string('Name', 'Name', method='jarowinkler', threshold=0.85, label='name')
    
    if 'Age' in df_new.columns and 'Age' in df_existing.columns:
        compare.exact('Age', 'Age', label='age')
    if 'Country/Territory' in df_new.columns and 'Country/Territory' in df_existing.columns:
        compare.exact('Country/Territory', 'Country/Territory', label='country')
    if 'Source' in df_new.columns and 'Source' in df_existing.columns:
        compare.string('Source', 'Source', threshold=0.7, label='source')  # BELANGRIJK!
    
    features = compare.compute(candidate_pairs, df_new, df_existing)
    
    # Classify
    matches = features[features.sum(axis=1) >= 2]
    potential_matches = features[(features.sum(axis=1) >= 1.5) & (features.sum(axis=1) < 2)]
    
    logger.info(f"✅ Found {len(matches)} definite matches")
    logger.info(f"⚠️ Found {len(potential_matches)} potential matches for review")
    
    # Split records
    matched_indices = set(matches.index.get_level_values(0))
    potential_indices = set(potential_matches.index.get_level_values(0))
    
    df_updates = df_new.loc[df_new.index.isin(matched_indices)].copy()
    df_review = df_new.loc[df_new.index.isin(potential_indices)].copy()
    df_new_records = df_new.loc[~df_new.index.isin(matched_indices | potential_indices)].copy()
    
    # Add match info
    for idx in matched_indices:
        if idx in matches.index.get_level_values(0):
            matched_existing_idx = matches.loc[idx].index[0]
            df_updates.loc[idx, 'matched_to'] = df_existing.loc[matched_existing_idx, 'Name']
    
    logger.info(f"\n{'='*60}")
    logger.info(f"📊 RESULTS: {len(df_updates)} updates, {len(df_new_records)} new, {len(df_review)} for review")
    logger.info(f"{'='*60}\n")
    
    # Save review
    if len(df_review) > 0:
        df_review.to_csv('records_for_review.csv', index=False)
        logger.info(f"💾 Saved {len(df_review)} records for review")
    
    # Process updates
    success_count = 0
    for idx, row in df_updates.iterrows():
        if 'matched_to' in row and pd.notna(row['matched_to']):
            record = row.to_dict()
            record['Name'] = row['matched_to']
            fixed_record = fix_types_for_supabase(record)
            
            try:
                client.table('Billionaires').upsert(fixed_record).execute()
                success_count += 1
            except Exception as e:  # Gebruik gewone Exception
                logger.error(f"Failed to update {row['Name']}: {e}")
    
    if success_count > 0:
        logger.info(f"✅ Successfully updated {success_count} records")
    
    # Insert new
    if len(df_new_records) > 0:
        records = fix_types_for_supabase(df_new_records)
        try:
            client.table('Billionaires').upsert(records).execute()
            logger.info(f"✅ Inserted {len(df_new_records)} new records")
        except Exception as e:
            logger.error(f"Failed to insert new records: {e}")
            # Try one by one
            for record in records:
                try:
                    client.table('Billionaires').upsert([record]).execute()
                except Exception as e2:
                    logger.error(f"Failed: {record.get('Name', 'unknown')}: {e2}")
    
    logger.info("\n🎉 Import complete!")

if __name__ == "__main__":
    main()
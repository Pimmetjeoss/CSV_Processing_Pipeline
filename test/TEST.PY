import pandas as pd
import numpy as np
import recordlinkage
from recordlinkage.preprocessing import clean
from supabase import create_client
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

def fix_types_for_supabase(data):
    """Fix data types for Supabase - convert properly to avoid type errors."""
    if isinstance(data, dict):
        # Single record
        return fix_single_record(data)
    elif isinstance(data, list):
        # Multiple records
        return [fix_single_record(record) for record in data]
    else:
        # DataFrame - convert to list of dicts with proper types
        return [fix_single_record(row) for row in data.to_dict('records')]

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
            if value is not None:
                # Convert to Python int (not numpy int64)
                fixed[key] = int(float(value)) if value != '' else None
        else:
            # Keep other values as-is (but convert numpy types to Python types)
            fixed[key] = str(value) if isinstance(value, (np.integer, np.floating)) else value
            
    return fixed

def main():
    load_dotenv()
    
    # Load CSV data
    df_new = pd.read_csv(os.getenv('CSV_FILE', 'test.csv'))
    logger.info(f"📊 Loaded {len(df_new)} records from CSV")
    
    # Basic cleaning
    df_new = df_new.map(lambda x: x.strip() if isinstance(x, str) else x)
    df_new = df_new.dropna(subset=['Name']).drop_duplicates(subset=['Name'])
    
    # Setup Supabase client
    client = create_client(
        os.getenv('SUPABASE_URL'),
        os.getenv('SUPABASE_SERVICE_ROLE_KEY') or os.getenv('SUPABASE_KEY')
    )
    
    # Load ALL existing records
    df_existing = load_all_records(client)
    
    if len(df_existing) == 0:
        # First import - just insert all
        records_to_insert = fix_types_for_supabase(df_new)
        result = client.table('Billionaires').upsert(records_to_insert).execute()
        logger.info(f"✅ Inserted {len(df_new)} new records")
        return
    
    # Prepare for matching
    df_new['name_clean'] = clean(df_new['Name'])
    df_existing['name_clean'] = clean(df_existing['Name'])
    
    # Create index - use multiple blocking strategies
    indexer = recordlinkage.Index()
    indexer.block('name_clean')  # Block on cleaned name
    if 'Country/Territory' in df_new.columns and 'Country/Territory' in df_existing.columns:
        indexer.add(recordlinkage.index.Block('Country/Territory'))  # Also block on country
    
    candidate_pairs = indexer.index(df_new, df_existing)
    logger.info(f"🔍 Found {len(candidate_pairs)} candidate pairs")
    
    if len(candidate_pairs) == 0:
        # No matches - all are new
        records_to_insert = fix_types_for_supabase(df_new)
        result = client.table('Billionaires').upsert(records_to_insert).execute()
        logger.info(f"✅ Inserted {len(df_new)} new records (no duplicates found)")
        return
    
    # Compare records
    compare = recordlinkage.Compare()
    compare.string('Name', 'Name', method='jarowinkler', threshold=0.85, label='name')
    
    if 'Age' in df_new.columns and 'Age' in df_existing.columns:
        compare.exact('Age', 'Age', label='age')
    if 'Country/Territory' in df_new.columns and 'Country/Territory' in df_existing.columns:
        compare.exact('Country/Territory', 'Country/Territory', label='country')
    if 'Source' in df_new.columns and 'Source' in df_existing.columns:
        compare.string('Source', 'Source', threshold=0.7, label='source')
    
    features = compare.compute(candidate_pairs, df_new, df_existing)
    
    # Simple classification: sum > 2 means match (adjust as needed)
    matches = features[features.sum(axis=1) >= 2]
    potential_matches = features[(features.sum(axis=1) >= 1.5) & (features.sum(axis=1) < 2)]
    
    logger.info(f"✅ Found {len(matches)} definite matches")
    logger.info(f"⚠️ Found {len(potential_matches)} potential matches for review")
    
    # Get matched indices
    matched_new_indices = set(matches.index.get_level_values(0))
    potential_indices = set(potential_matches.index.get_level_values(0))
    
    # Split records
    df_updates = df_new.loc[df_new.index.isin(matched_new_indices)].copy()
    df_review = df_new.loc[df_new.index.isin(potential_indices)].copy()
    df_new_records = df_new.loc[~df_new.index.isin(matched_new_indices | potential_indices)].copy()
    
    # Add match info for updates
    for idx in matched_new_indices:
        if idx in matches.index.get_level_values(0):
            matched_existing_idx = matches.loc[idx].index[0]
            df_updates.loc[idx, 'matched_to'] = df_existing.loc[matched_existing_idx, 'Name']
    
    # Display results
    logger.info(f"\n{'='*60}")
    logger.info(f"📊 RESULTS: {len(df_updates)} updates, {len(df_new_records)} new, {len(df_review)} for review")
    logger.info(f"{'='*60}\n")
    
    # Save review records
    if len(df_review) > 0:
        df_review.to_csv('records_for_review.csv', index=False)
        logger.info(f"💾 Saved {len(df_review)} records for review")
    
    # Process updates
    success_count = 0
    for idx, row in df_updates.iterrows():
        if 'matched_to' in row and pd.notna(row['matched_to']):
            record = row.to_dict()
            record['Name'] = row['matched_to']  # Use matched name as key
            
            # Fix types and clean
            fixed_record = fix_types_for_supabase(record)
            
            try:
                result = client.table('Billionaires').upsert(fixed_record).execute()
                success_count += 1
            except Exception as e:
                logger.error(f"Failed to update {row['Name']}: {e}")
    
    if success_count > 0:
        logger.info(f"✅ Successfully updated {success_count} records")
    
    # Insert new records
    if len(df_new_records) > 0:
        records_to_insert = fix_types_for_supabase(df_new_records)
        try:
            result = client.table('Billionaires').upsert(records_to_insert).execute()
            logger.info(f"✅ Inserted {len(df_new_records)} new records")
        except Exception as e:
            logger.error(f"Failed to insert new records: {e}")
            # Try one by one if bulk fails
            for record in records_to_insert:
                try:
                    result = client.table('Billionaires').upsert([record]).execute()
                except Exception as e2:
                    logger.error(f"Failed to insert {record.get('Name', 'unknown')}: {e2}")
    
    logger.info("\n🎉 Import complete!")

if __name__ == "__main__":
    main()
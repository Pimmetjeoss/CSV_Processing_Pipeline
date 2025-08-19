import pandas as pd
import pandera.pandas as pa
from pandera.typing import DataFrame
from supabase import create_client
from supabase.lib.client_options import ClientOptions
from dotenv import load_dotenv
import os
import logging
from fuzzywuzzy import fuzz, process
import re

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

# Enhanced schema (same as before)
class BillionairesSchema(pa.DataFrameModel):
    Rank: pa.typing.Series[int] = pa.Field(ge=1, le=10000, nullable=True)
    Name: pa.typing.Series[str] = pa.Field(str_length={"min_value": 1, "max_value": 100}, unique=True)
    Net_Worth: pa.typing.Series[str] = pa.Field(alias="Net Worth", nullable=True)
    Change: pa.typing.Series[str] = pa.Field(nullable=True)
    Percentage_Change: pa.typing.Series[str] = pa.Field(alias="Percentage Change", nullable=True)
    Age: pa.typing.Series[int] = pa.Field(ge=0, le=150, nullable=True)
    Source: pa.typing.Series[str] = pa.Field(nullable=True)
    Country_Territory: pa.typing.Series[str] = pa.Field(alias="Country/Territory", nullable=True)
    
    @pa.check("Net Worth")
    def validate_net_worth(cls, series: pd.Series) -> pd.Series:
        return series.str.match(r'^\$[\d,.]+ [BMK]?$', na=True)
    
    @pa.check("Age")
    def reasonable_age(cls, series: pd.Series) -> pd.Series:
        return (series.isna()) | (series.between(18, 120))
    
    class Config:
        coerce = True

# ==================== FUZZY MATCHING FUNCTIONS ====================

def clean_name(name):
    """
    Clean and normalize names for better matching.
    Removes suffixes, normalizes spacing, converts to lowercase.
    """
    if not name:
        return ""
    
    # Remove common suffixes (Jr., Sr., III, etc.)
    name = re.sub(r'\s+(Jr\.?|Sr\.?|II|III|IV|V)$', '', name, flags=re.IGNORECASE)
    
    # Remove special characters but keep spaces and hyphens
    name = re.sub(r'[^a-zA-Z0-9\s\-]', '', name)
    
    # Normalize whitespace and convert to lowercase
    name = ' '.join(name.split()).lower()
    
    return name

def get_existing_names(client, table='Billionaires'):
    """
    Fetch ALL existing names from the database for matching.
    FIXED: Now fetches ALL records, not just first 1000
    """
    try:
        all_names = {}
        page_size = 1000
        offset = 0
        
        while True:
            # Fetch in batches to handle large datasets
            result = client.table(table).select('Name').range(offset, offset + page_size - 1).execute()
            
            if not result.data:
                break
                
            for record in result.data:
                name = record['Name']
                all_names[name] = clean_name(name)
            
            if len(result.data) < page_size:
                break
                
            offset += page_size
        
        logger.info(f"📊 Loaded {len(all_names)} existing names from database")
        return all_names
        
    except Exception as e:
        logger.error(f"Failed to fetch existing names: {e}")
        return {}

def fuzzy_match_names(new_df, existing_names, threshold=85, debug=False):
    """
    Match new names against existing database names using fuzzy matching.
    
    Args:
        new_df: DataFrame with new data
        existing_names: Dict of {original_name: cleaned_name} from database
        threshold: Minimum similarity score (0-100) to consider a match
        debug: If True, print detailed matching info
    
    Returns:
        DataFrame with added columns for matching results
    """
    # Add columns for matching results
    new_df['matched_name'] = None
    new_df['match_confidence'] = 0.0
    new_df['needs_review'] = False
    
    # Clean names for matching
    new_df['clean_name'] = new_df['Name'].apply(clean_name)
    
    # Create reverse mapping for lookups
    clean_to_original = {v: k for k, v in existing_names.items()}
    
    for idx, row in new_df.iterrows():
        new_name_clean = row['clean_name']
        original_name = row['Name']
        
        if debug:
            logger.info(f"\n🔍 Checking: '{original_name}' (cleaned: '{new_name_clean}')")
        
        # Skip if exact match exists
        if original_name in existing_names:
            new_df.at[idx, 'matched_name'] = original_name
            new_df.at[idx, 'match_confidence'] = 100.0
            if debug:
                logger.info(f"  → Exact match found!")
            continue
        
        # Try fuzzy matching with multiple algorithms
        if existing_names:
            # Try different fuzzy matching algorithms
            match_results = []
            
            # Method 1: Basic ratio
            match1 = process.extractOne(
                new_name_clean,
                existing_names.values(),
                scorer=fuzz.ratio
            )
            if match1:
                match_results.append(('ratio', match1))
            
            # Method 2: Partial ratio (good for substring matches)
            match2 = process.extractOne(
                new_name_clean,
                existing_names.values(),
                scorer=fuzz.partial_ratio
            )
            if match2:
                match_results.append(('partial', match2))
            
            # Method 3: Token sort ratio (good for reordered words)
            match3 = process.extractOne(
                new_name_clean,
                existing_names.values(),
                scorer=fuzz.token_sort_ratio
            )
            if match3:
                match_results.append(('token_sort', match3))
            
            # Pick the best match
            best_match = None
            best_score = 0
            best_method = None
            
            for method, (matched_clean_name, confidence) in match_results:
                if confidence > best_score:
                    best_score = confidence
                    best_match = matched_clean_name
                    best_method = method
            
            if debug and best_match:
                original_match = clean_to_original.get(best_match)
                logger.info(f"  → Best match: '{original_match}' (score: {best_score:.1f}%, method: {best_method})")
            
            if best_score >= threshold:
                # Found a good match
                matched_original = clean_to_original.get(best_match)
                new_df.at[idx, 'matched_name'] = matched_original
                new_df.at[idx, 'match_confidence'] = best_score
                
                # Flag for review if confidence is below 95
                if best_score < 95:
                    new_df.at[idx, 'needs_review'] = True
                    logger.warning(f"⚠️ Potential match needs review: '{original_name}' → '{matched_original}' (confidence: {best_score:.1f}%)")
                else:
                    logger.info(f"✅ Matched: '{original_name}' → '{matched_original}' (confidence: {best_score:.1f}%)")
            else:
                if debug:
                    logger.info(f"  → No match found (best score: {best_score:.1f}% < threshold: {threshold}%)")
    
    return new_df

def safe_upload_with_matching(client, data, table='Billionaires'):
    """
    Upload data with fuzzy name matching to prevent duplicates.
    """
    try:
        # Separate matched and new records
        matched_records = data[data['matched_name'].notna()].copy()
        new_records = data[data['matched_name'].isna()].copy()
        
        results = {
            'updated': 0,
            'inserted': 0,
            'needs_review': 0,
            'failed': 0
        }
        
        # Update matched records (use matched_name as key)
        if len(matched_records) > 0:
            for idx, row in matched_records.iterrows():
                try:
                    # Use the matched name as the key for updating
                    update_record = row.drop(['matched_name', 'match_confidence', 
                                             'needs_review', 'clean_name'], errors='ignore').to_dict()
                    update_record['Name'] = row['matched_name']  # Use existing name as key
                    
                    result = client.table(table).upsert(
                        [update_record],
                        on_conflict='Name'
                    ).execute()
                    
                    results['updated'] += 1
                    
                except Exception as e:
                    logger.error(f"Failed to update {row['Name']}: {e}")
                    results['failed'] += 1
            
            results['needs_review'] = matched_records['needs_review'].sum()
            logger.info(f"✅ Updated {results['updated']} existing records")
            
        # Insert new records
        if len(new_records) > 0:
            upload_data = new_records.drop(columns=['matched_name', 'match_confidence', 
                                                   'needs_review', 'clean_name'], errors='ignore')
            
            result = client.table(table).upsert(
                upload_data.to_dict('records'),
                on_conflict='Name'
            ).execute()
            
            results['inserted'] = len(new_records)
            logger.info(f"✅ Inserted {results['inserted']} new records")
        
        return results
        
    except Exception as e:
        logger.error(f"Upload failed: {e}")
        raise

# ==================== MAIN PIPELINE WITH FUZZY MATCHING ====================

def main():
    # Load environment variables
    load_dotenv()
    
    # Read CSV
    df = pd.read_csv(os.getenv('CSV_FILE', 'billionaires.csv'))
    logger.info(f"📊 Original: {len(df)} records")
    
    # Clean data
    df = df.map(lambda x: x.strip() if isinstance(x, str) else x)
    df = df.dropna(subset=['Name']).drop_duplicates(subset=['Name'])
    logger.info(f"🧹 After cleaning: {len(df)} records")
    
    # Validate with Pandera
    try:
        validated_df = BillionairesSchema.validate(df, lazy=True)
        logger.info(f"✅ All {len(validated_df)} records passed validation!")
    except pa.errors.SchemaErrors as exc:
        logger.error(f"❌ Validation errors: {exc.failure_cases.head()}")
        valid_indices = ~df.index.isin(exc.failure_cases['index'].unique())
        validated_df = df[valid_indices]
        logger.warning(f"⚠️ Continuing with {len(validated_df)} valid records")
    
    if len(validated_df) > 0:
        # Setup Supabase client
        client_options = ClientOptions(auto_refresh_token=False, persist_session=False)
        service_key = os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        api_key = service_key or os.getenv('SUPABASE_KEY')
        
        client = create_client(os.getenv('SUPABASE_URL'), api_key, options=client_options)
        
        # Get ALL existing names from database (FIXED!)
        existing_names = get_existing_names(client)
        
        # Perform fuzzy matching with debug mode for testing
        logger.info("🔍 Starting fuzzy name matching...")
        
        # Set debug=True to see detailed matching info
        debug_mode = os.getenv('DEBUG_MATCHING', 'false').lower() == 'true'
        matched_df = fuzzy_match_names(validated_df, existing_names, threshold=85, debug=debug_mode)
        
        # Show matching summary
        total_matched = matched_df['matched_name'].notna().sum()
        total_new = matched_df['matched_name'].isna().sum()
        total_review = matched_df['needs_review'].sum()
        
        logger.info("\n" + "="*60)
        logger.info("📊 MATCHING SUMMARY:")
        logger.info(f"  🔄 Records to update (matched): {total_matched}")
        logger.info(f"  ➕ New records to insert: {total_new}")
        logger.info(f"  ⚠️  Records needing review: {total_review}")
        logger.info("="*60 + "\n")
        
        # Save records needing review to CSV for manual inspection
        if total_review > 0:
            review_df = matched_df[matched_df['needs_review']][
                ['Name', 'matched_name', 'match_confidence', 'Net Worth', 'Country/Territory']
            ]
            review_df.to_csv('records_for_review.csv', index=False)
            logger.info("💾 Saved records needing review to 'records_for_review.csv'")
        
        # Show what will be updated if in debug mode
        if debug_mode and total_matched > 0:
            logger.info("\n📋 Matches that will be updated:")
            for idx, row in matched_df[matched_df['matched_name'].notna()].iterrows():
                logger.info(f"  '{row['Name']}' → '{row['matched_name']}' ({row['match_confidence']:.1f}%)")
        
        # Upload with matching
        results = safe_upload_with_matching(client, matched_df)
        
        # Final report
        logger.info("\n" + "="*60)
        logger.info("📊 UPLOAD SUMMARY:")
        logger.info(f"  ✅ Updated existing records: {results['updated']}")
        logger.info(f"  ➕ Inserted new records: {results['inserted']}")
        logger.info(f"  ⚠️  Records flagged for review: {results['needs_review']}")
        if results['failed'] > 0:
            logger.info(f"  ❌ Failed updates: {results['failed']}")
        logger.info("="*60)

if __name__ == "__main__":
    main()
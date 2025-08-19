import pandas as pd
import pandera.pandas as pa
from pandera.typing import DataFrame
from supabase import create_client
from supabase.lib.client_options import ClientOptions
from dotenv import load_dotenv
import os
from datetime import datetime
import logging

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

# Enhanced schema with custom checks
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
        """Check if Net Worth follows format: $XXX.X B/M/K"""
        return series.str.match(r'^\$[\d,.]+ [BMK]?$', na=True)
    
    @pa.check("Age")
    def reasonable_age(cls, series: pd.Series) -> pd.Series:
        """Ensure ages are reasonable for billionaires"""
        return (series.isna()) | (series.between(18, 120))
    
    class Config:
        coerce = True  # Auto-convert data types where possible

# FIXED: Safe Supabase upload with proper error handling
def safe_upload(client, data, table='Billionaires'):
    """
    Upload data to Supabase with proper error handling.
    The Supabase client automatically raises exceptions on errors,
    so we don't need to check for result.error
    """
    try:
        result = client.table(table).upsert(data, on_conflict='Name').execute()
        # If we get here, the upload was successful (no exception thrown)
        logger.info(f"✅ Successfully uploaded {len(data)} records")
        return result
    except Exception as e:
        logger.error(f"Upload failed: {e}")
        raise

# Main pipeline
load_dotenv()
df = pd.read_csv(os.getenv('CSV_FILE', 'billionaires.csv'))

# Clean data
logger.info(f"📊 Original: {len(df)} records")
df = df.map(lambda x: x.strip() if isinstance(x, str) else x)
df = df.dropna(subset=['Name']).drop_duplicates(subset=['Name'])
logger.info(f"🧹 After cleaning: {len(df)} records")

# Validate with detailed error reporting
try:
    validated_df = BillionairesSchema.validate(df, lazy=True)
    logger.info(f"✅ All {len(validated_df)} records passed validation!")
    
    # Show data quality metrics
    logger.info("\n📈 Data Quality Report:")
    logger.info(f"  • Records with Age: {validated_df['Age'].notna().sum()}")
    logger.info(f"  • Unique Countries: {validated_df['Country/Territory'].nunique()}")
    logger.info(f"  • Average Age: {validated_df['Age'].mean():.1f}")
    
except pa.errors.SchemaErrors as exc:
    logger.error("\n❌ Validation Errors Found:")
    error_summary = exc.failure_cases.groupby(['column', 'check']).size()
    logger.error(error_summary)
    logger.error(f"\nFirst 5 errors:\n{exc.failure_cases.head()}")
    
    # Optional: save invalid records for review
    exc.failure_cases.to_csv('validation_errors.csv', index=False)
    logger.info("💾 Error details saved to 'validation_errors.csv'")
    
    # Continue with valid records only
    valid_indices = ~df.index.isin(exc.failure_cases['index'].unique())
    validated_df = df[valid_indices]
    logger.warning(f"⚠️  Continuing with {len(validated_df)} valid records")

# Upload to Supabase
if len(validated_df) > 0:
    logger.info(f"📤 Starting upload of {len(validated_df)} records to Supabase")
    
    # Optimize client for batch operations
    client_options = ClientOptions(auto_refresh_token=False, persist_session=False)
    service_key = os.getenv('SUPABASE_SERVICE_ROLE_KEY')
    api_key = service_key or os.getenv('SUPABASE_KEY')
    
    client = create_client(os.getenv('SUPABASE_URL'), api_key, options=client_options)
    
    if service_key:
        logger.info("🔑 Using service role key for optimized batch processing")
    else:
        logger.info("🔑 Using anon key (make sure RLS policies allow INSERT)")
    
    # Performance monitoring (optional)
    if os.getenv('DEBUG_PERFORMANCE'):
        import time
        start_time = time.time()
        try:
            test_query = client.table('Billionaires').select('*').limit(1).execute()
            query_time = time.time() - start_time
            logger.info(f"⚡ Performance test: Query executed in {query_time:.3f}s")
        except Exception as e:
            logger.warning(f"Performance monitoring unavailable: {e}")
    
    # Connection validation
    try:
        test_result = client.table('Billionaires').select('*').limit(1).execute()
        logger.info("🔌 Connection validated, ready for batch upload")
    except Exception as e:
        logger.error(f"❌ Connection test failed: {e}")
        raise
    
    # Batch upload with fixed error handling
    uploaded = 0
    failed_batches = []
    
    for i in range(0, len(validated_df), 500):
        batch = validated_df.iloc[i:i+500]
        batch_num = i//500 + 1
        
        try:
            logger.info(f"📦 Uploading batch {batch_num} ({len(batch)} records)...")
            safe_upload(client, batch.to_dict('records'))
            uploaded += len(batch)
            logger.info(f"✅ Batch {batch_num} complete: {uploaded}/{len(validated_df)} total records uploaded")
        except Exception as e:
            logger.error(f"❌ Batch {batch_num} failed: {e}")
            failed_batches.append(batch_num)
            logger.info(f"⏭️  Continuing with next batch...")
    
    # Final report
    logger.info("\n" + "="*60)
    logger.info("📊 UPLOAD SUMMARY:")
    logger.info(f"  ✅ Successfully uploaded: {uploaded}/{len(validated_df)} records")
    
    if failed_batches:
        logger.warning(f"  ❌ Failed batches: {failed_batches}")
    else:
        logger.info("  🎉 All batches uploaded successfully!")
    
    # Verify upload by counting records in database
    try:
        count_result = client.table('Billionaires').select('*', count='exact').execute()
        db_count = count_result.count if hasattr(count_result, 'count') else len(count_result.data)
        logger.info(f"  📈 Total records now in database: {db_count}")
    except Exception as e:
        logger.info(f"  ℹ️  Could not verify database count: {e}")
    
    logger.info("="*60)
else:
    logger.warning("⚠️  No valid records to upload")
from fastapi import FastAPI, UploadFile, File, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd
import io
import tempfile
import os
from import_advanced_linkage import robust_csv_loader, main as process_csv

app = FastAPI()

# CORS voor Vercel
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.post("/upload")
async def upload_csv(file: UploadFile = File(...)):
    if not file.filename.endswith('.csv'):
        raise HTTPException(400, "Only CSV files allowed")
    
    # Save uploaded file temporarily
    with tempfile.NamedTemporaryFile(delete=False, suffix='.csv') as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = tmp.name
    
    try:
        # Use robust_csv_loader from import_advanced_linkage
        df = robust_csv_loader(tmp_path)
        
        # Clean up temp file
        os.unlink(tmp_path)
        
        return {
            "filename": file.filename,
            "rows": len(df),
            "columns": list(df.columns),
            "data": df.head(100).to_dict('records')  # Return first 100 rows
        }
    except Exception as e:
        os.unlink(tmp_path)
        raise HTTPException(500, f"Error processing CSV: {str(e)}")

@app.post("/process")
async def process_csv_endpoint(file: UploadFile = File(...)):
    """Full import_advanced_linkage processing"""
    if not file.filename.endswith('.csv'):
        raise HTTPException(400, "Only CSV files allowed")
    
    # Save and set env var for processing
    with tempfile.NamedTemporaryFile(delete=False, suffix='.csv') as tmp:
        content = await file.read()
        tmp.write(content)
        os.environ['CSV_FILE'] = tmp.name
    
    try:
        # Run full processing
        process_csv()
        os.unlink(os.environ['CSV_FILE'])
        return {"status": "success", "message": "CSV processed and imported"}
    except Exception as e:
        os.unlink(os.environ['CSV_FILE'])
        raise HTTPException(500, f"Processing error: {str(e)}")

@app.post("/process-full")
async def process_with_linkage(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """Full import_advanced_linkage processing with ALL functionality"""
    if not file.filename.endswith('.csv'):
        raise HTTPException(400, "Only CSV files allowed")
    
    # Save temp file
    with tempfile.NamedTemporaryFile(delete=False, suffix='.csv') as tmp:
        content = await file.read()
        tmp.write(content)
        os.environ['CSV_FILE'] = tmp.name
    
    # Run je EXACTE bestaande main() functie in background
    background_tasks.add_task(process_csv)
    
    return {
        "status": "started", 
        "message": "Full import_advanced_linkage processing started in background",
        "filename": file.filename
    }

@app.get("/")
async def health():
    return {"status": "alive", "endpoints": ["/upload", "/process", "/process-full", "/docs"]}
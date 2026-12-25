import os
import sqlite3
from typing import List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import google.generativeai as genai

# Initialize FastAPI Application
app = FastAPI(
    title="EndoTrack API",
    description="Multi-User Symptom Tracking & AI Clinical Brief Backend Service",
    version="3.0.0"
)

# Configure CORS Middleware for Render deployment and local React development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize Gemini AI Configuration
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)

# --- Database Setup (SQLite for Persistent Multi-User Storage) ---
DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "endotrack.db")

def init_db():
    """Initializes the SQLite database table if it doesn't exist."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS symptom_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            date TEXT NOT NULL,
            cycle_day INTEGER NOT NULL,
            pain_level INTEGER NOT NULL,
            primary_location TEXT NOT NULL,
            gi_distress INTEGER NOT NULL,
            fatigue_level INTEGER NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

# Initialize DB on server start
init_db()

# --- Pydantic Data Schemas ---

class SymptomEntry(BaseModel):
    user_id: str = Field(default="default_user", description="Unique identifier for each user/patient")
    date: str
    cycle_day: int
    pain_level: int = Field(..., ge=1, le=10)
    primary_location: str
    gi_distress: bool
    fatigue_level: int = Field(..., ge=1, le=10)
    notes: Optional[str] = ""

class SummaryRequest(BaseModel):
    patient_id: str
    entries: List[SymptomEntry]

class QARequest(BaseModel):
    question: str

# --- API Routes ---

@app.get("/api/health")
def health_check():
    """Health check endpoint to verify backend service and database status."""
    return {
        "status": "online",
        "service": "EndoTrack Backend",
        "version": "3.0.0",
        "database": "connected"
    }

@app.post("/api/symptoms")
def create_symptom_log(entry: SymptomEntry):
    """Saves a daily symptom entry into SQLite associated with a specific user_id."""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO symptom_logs 
            (user_id, date, cycle_day, pain_level, primary_location, gi_distress, fatigue_level, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            entry.user_id,
            entry.date,
            entry.cycle_day,
            entry.pain_level,
            entry.primary_location,
            1 if entry.gi_distress else 0,
            entry.fatigue_level,
            entry.notes
        ))
        conn.commit()
        conn.close()
        return {
            "status": "success",
            "message": f"Symptom log saved successfully for user '{entry.user_id}'"
        }
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Database error: {str(err)}")

@app.get("/api/symptoms/{user_id}")
def get_user_symptom_logs(user_id: str):
    """Retrieves all historical symptom entries for a specific user_id."""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT date, cycle_day, pain_level, primary_location, gi_distress, fatigue_level, notes
            FROM symptom_logs 
            WHERE user_id = ? 
            ORDER BY date ASC
        """, (user_id,))
        rows = cursor.fetchall()
        conn.close()

        logs = [
            {
                "date": row[0],
                "cycle_day": row[1],
                "pain_level": row[2],
                "primary_location": row[3],
                "gi_distress": bool(row[4]),
                "fatigue_level": row[5],
                "notes": row[6] or ""
            }
            for row in rows
        ]

        return {
            "status": "success",
            "user_id": user_id,
            "total_logs": len(logs),
            "data": logs
        }
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Database error: {str(err)}")

@app.post("/api/generate-summary")
def generate_doctor_summary(payload: SummaryRequest):
    """Synthesizes historical symptom logs into a structured Doctor Brief using Gemini AI."""
    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=500, 
            detail="Gemini API Key is missing in environment variables."
        )

    if not payload.entries:
        raise HTTPException(
            status_code=400, 
            detail="No symptom logs provided for analysis."
        )

    logs_text = "\n".join([
        f"- Date: {e.date} (Cycle Day {e.cycle_day}): Pain Severity {e.pain_level}/10 [{e.primary_location}], GI Distress: {e.gi_distress}, Fatigue: {e.fatigue_level}/10. Notes: '{e.notes}'"
        for e in payload.entries
    ])

    prompt = f"""
    You are an AI clinical assistant helping synthesize patient symptom history for a gynecologist appointment.
    Analyze the following patient logs and produce a clear, professional 'Doctor Consultation Brief':

    Structure the summary into 3 key sections:
    1. Pain Patterns & Peak Cycles (Correlate pain intensity with cycle days)
    2. Gastrointestinal & Systemic Indicators (Highlight GI distress, fatigue, and pain locations)
    3. Clinical Discussion Key Points (Suggest non-diagnostic topics such as pelvic MRI, ultrasound, or laparoscopy)

    Patient Symptom History:
    {logs_text}

    MANDATORY DISCLAIMER: Conclude with an explicit statement that this summary is a tracking synthesis tool intended for communication and does not constitute a formal diagnosis.
    """

    try:
        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        return {
            "status": "success",
            "summary": response.text
        }
    except Exception as err:
        raise HTTPException(
            status_code=500, 
            detail=f"AI Service Error: {str(err)}"
        )

@app.post("/api/chat-qa")
def educational_qa(req: QARequest):
    """Provides evidence-based educational Q&A regarding endometriosis with medical safety guardrails."""
    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=500, 
            detail="Gemini API Key is missing in environment variables."
        )

    system_instruction = (
        "You are an empathetic medical educator specializing in endometriosis. "
        "Answer patient questions using verified evidence-based information. "
        "Emphasize that you cannot diagnose medical conditions and strongly recommend consulting a medical professional."
    )

    try:
        model = genai.GenerativeModel("gemini-1.5-flash", system_instruction=system_instruction)
        response = model.generate_content(req.question)
        return {
            "status": "success",
            "answer": response.text
        }
    except Exception as err:
        raise HTTPException(
            status_code=500, 
            detail=f"AI Service Error: {str(err)}"
        )

# --- Serving Built React Single-Page App (SPA) ---

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "..", "frontend", "dist")

# Mount React static compiled assets
assets_dir = os.path.join(DIST_DIR, "assets")
if os.path.exists(assets_dir):
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    """Serves static files or falls back to index.html for React SPA routing."""
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found")

    index_path = os.path.join(DIST_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)

    return {
        "status": "online",
        "message": "EndoTrack Backend is live. Build the frontend (npm run build) to serve UI components."
    }
    import csv
import io
from fastapi.responses import StreamingResponse

@app.get("/api/admin/users")
def list_all_users():
    """Returns a list of every unique user_id and how many logs they have."""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT user_id, COUNT(*) as log_count
            FROM symptom_logs
            GROUP BY user_id
            ORDER BY user_id ASC
        """)
        rows = cursor.fetchall()
        conn.close()

        users = [{"user_id": r[0], "log_count": r[1]} for r in rows]
        return {"status": "success", "total_users": len(users), "users": users}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Database error: {str(err)}")


@app.get("/api/admin/export-csv")
def export_all_data_csv():
    """Downloads every participant's symptom logs as a CSV spreadsheet."""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, user_id, date, cycle_day, pain_level, primary_location, gi_distress, fatigue_level, notes, created_at
            FROM symptom_logs
            ORDER BY user_id ASC, date ASC
        """)
        rows = cursor.fetchall()
        conn.close()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "id", "user_id", "date", "cycle_day", "pain_level",
            "primary_location", "gi_distress", "fatigue_level", "notes", "created_at"
        ])
        writer.writerows(rows)
        output.seek(0)

        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=endotrack_all_data.csv"}
        )
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Export error: {str(err)}")


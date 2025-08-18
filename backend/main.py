import os
import asyncio
import json
import hashlib
from typing import Optional, Any, Dict, List
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from dotenv import load_dotenv
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from datetime import datetime
import re
import aioboto3

# Import configuration
from config import (
    ENVIRONMENT, ALLOWED_ORIGINS,
    get_database_info, is_production,
    S3_REGION, S3_BUCKET, S3_RAW_PREFIX, S3_CLICKED_PREFIX
)

load_dotenv()

app = FastAPI(title="ChatGPT Product Ingest API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"^chrome-extension://.*$",
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

aws_session: Optional[aioboto3.Session] = None

class IngestPayload(BaseModel):
    source: str = "chatgpt-extension"
    conversation_id: Optional[str] = None
    title: Optional[str] = None
    raw_chatgpt_text: Optional[str] = ""
    user_prompt_text: Optional[str] = None  # NEW: capture user's prompt
    carousel_items: Optional[List[Dict[str, Any]]] = None
    # Backward-compat fields retained but ignored
    product_object: Optional[Dict[str, Any]] = None
    merchant_default: Optional[str] = None
    price_text: Optional[str] = None
    price_numeric: Optional[float] = None
    delivery_by: Optional[str] = None
    free_delivery: Optional[bool] = None
    min_spend_for_free_delivery: Optional[float] = None
    geotags: Optional[Dict[str,Any]] = None
    heuristics: Optional[Dict[str,Any]] = None
    avg_rating: Optional[float] = None
    num_ratings: Optional[int] = None

class EventLogPayload(BaseModel):
    source: str = "chatgpt-extension"
    conversation_id: Optional[str] = None
    product_hint: Optional[str] = None
    clicked_at: Optional[str] = None  # ISO string
    events: List[Dict[str, Any]]

def _sanitize_id(text: str) -> str:
    t = (text or "").strip()
    return re.sub(r"[^a-zA-Z0-9_-]", "", t) or "noid"

def _now_iso() -> str:
    return datetime.utcnow().isoformat()

def _build_raw_key(conversation_id: str, content_hash: str, captured_at: str) -> str:
    date_part = (captured_at or _now_iso())[:10]
    conv = _sanitize_id(conversation_id or "noid")
    return f"{S3_RAW_PREFIX}/{date_part}/{conv}/{content_hash}.json"

def _build_clicked_key(conversation_id: str, content_hash: str, captured_at: str) -> str:
    date_part = (captured_at or _now_iso())[:10]
    conv = _sanitize_id(conversation_id or "noid")
    return f"{S3_CLICKED_PREFIX}/{date_part}/{conv}/{content_hash}.json"

@app.on_event("startup")
async def startup():
    global aws_session
    aws_session = aioboto3.Session(region_name=S3_REGION)
    # Verify S3 bucket access
    try:
        async with aws_session.client("s3", region_name=S3_REGION) as s3:
            await s3.head_bucket(Bucket=S3_BUCKET)
        print("✅ Connected to S3 bucket", S3_BUCKET)
    except Exception as e:
        print("❌ S3 bucket check failed:", e)
        # Do not crash; endpoints will raise on use
    # Ensure event_logs directory exists under static
    event_dir = os.path.join(os.path.dirname(__file__), "static", "event_logs")
    os.makedirs(event_dir, exist_ok=True)

@app.on_event("shutdown")
async def shutdown():
    # No explicit shutdown needed for aioboto3
    return

# -------------------------
# API ROUTES under /api
# -------------------------

@app.post("/api/ingest")
async def ingest(payload: IngestPayload):
    global aws_session
    if aws_session is None:
        raise HTTPException(503, "Storage not ready")
    raw_text = payload.raw_chatgpt_text or ""
    user_prompt = payload.user_prompt_text or ""
    conv_id = (payload.conversation_id or "").strip()
    title = (payload.title or (raw_text.split("\n")[0].strip() if raw_text else None))

    # Generate content hash for idempotency
    content_for_hash = f"{conv_id}|{raw_text.strip()}|{user_prompt.strip()}"
    content_hash = hashlib.sha256(content_for_hash.encode("utf-8")).hexdigest()

    captured_at = _now_iso()
    obj = {
        "id": content_hash,
        "captured_at": captured_at,
        "source": payload.source,
        "conversation_id": conv_id or None,
        "title": title,
        "raw_chatgpt_text": raw_text,
        "user_prompt_text": user_prompt or None,
        "carousel_items": payload.carousel_items or None,
        "content_hash": content_hash,
    }
    key = _build_raw_key(conv_id, content_hash, captured_at)

    try:
        async with aws_session.client("s3", region_name=S3_REGION) as s3:
            # Check for duplicate
            try:
                await s3.head_object(Bucket=S3_BUCKET, Key=key)
                return {"ok": True, "inserted_id": content_hash, "status": "duplicate_skipped"}
            except Exception:
                # Not found -> proceed to upload
                pass
            await s3.put_object(
                Bucket=S3_BUCKET,
                Key=key,
                Body=json.dumps(obj).encode("utf-8"),
                ContentType="application/json",
            )
        return {"ok": True, "inserted_id": content_hash, "status": "inserted"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/event-log")
async def save_event_log(payload: EventLogPayload):
    # sanitize filename
    ts = payload.clicked_at or datetime.utcnow().isoformat()
    safe_ts = re.sub(r"[^0-9T:_-]", "", ts).replace(":", "-")
    hint = (payload.product_hint or "product").strip().lower()[:60]
    hint = re.sub(r"[^a-z0-9_-]+", "-", hint) or "product"
    conv = (payload.conversation_id or "noid").strip()
    conv_safe = re.sub(r"[^a-zA-Z0-9_-]", "", conv) or "noid"

    event_dir = os.path.join(os.path.dirname(__file__), "static", "event_logs")
    os.makedirs(event_dir, exist_ok=True)
    fname = f"{safe_ts}__{conv_safe}__{hint}.json"
    fpath = os.path.join(event_dir, fname)

    data = {
        "source": payload.source,
        "conversation_id": payload.conversation_id,
        "product_hint": payload.product_hint,
        "clicked_at": ts,
        "events": payload.events,
    }
    try:
        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        raise HTTPException(500, f"Failed to write event log: {e}")

    # Try to extract and persist product_entity objects from events
    try:
        saved_entities = await persist_product_entities_from_events(
            events=payload.events or [],
            conversation_id=payload.conversation_id or "",
            source=payload.source or "chatgpt-extension",
            related_filename=fname,
        )
    except Exception as e:
        # Don't fail the logging endpoint if persistence fails
        saved_entities = {"error": str(e)}

    # Return public URL under static
    url_path = f"/event_logs/{fname}"
    return {"ok": True, "file": url_path, "filename": fname, "entities": saved_entities}

@app.get("/api/event-log/list")
async def list_event_logs():
    event_dir = os.path.join(os.path.dirname(__file__), "static", "event_logs")
    os.makedirs(event_dir, exist_ok=True)
    files = []
    try:
        for name in sorted(os.listdir(event_dir), reverse=True):
            if not name.endswith('.json'): continue
            full = os.path.join(event_dir, name)
            size = os.path.getsize(full)
            files.append({"name": name, "url": f"/event_logs/{name}", "size": size})
    except FileNotFoundError:
        pass
    return {"ok": True, "files": files}

@app.get("/health")
async def health_check():
    """Health check endpoint for App Runner"""
    try:
        async with aws_session.client("s3", region_name=S3_REGION) as s3:
            await s3.head_bucket(Bucket=S3_BUCKET)
        return {"status": "healthy", "storage": "s3", **get_database_info()}
    except Exception as e:
        return {"status": "unhealthy", "error": str(e), "environment": ENVIRONMENT}

@app.get("/")
async def root():
    """Root endpoint for App Runner health checks"""
    return {
        "message": "ChatGPT Product Scraper API", 
        "status": "running", 
        **get_database_info()
    }

@app.get("/test")
async def test_page():
    """Test page for the Chrome extension"""
    html_content = """
<!DOCTYPE html>
<html>
<head>
    <title>Extension Test Page</title>
    <style>
        body { font-family: Arial, sans-serif; margin: 20px; }
        .status { padding: 10px; margin: 10px 0; border-radius: 5px; }
        .success { background-color: #d4edda; color: #155724; border: 1px solid #c3e6cb; }
        .error { background-color: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }
        .info { background-color: #d1ecf1; color: #0c5460; border: 1px solid #bee5eb; }
        button { padding: 10px 20px; font-size: 16px; margin: 10px; }
        #console { background: #f8f9fa; padding: 10px; border: 1px solid #dee2e6; border-radius: 5px; margin: 10px 0; font-family: monospace; }
    </style>
</head>
<body>
    <h1>ChatGPT Extension Test Page</h1>
    <p>This page tests if the Chrome extension is working properly.</p>
    
    <div id="status"></div>
    
    <button onclick="testExtension()">Test Extension Communication</button>
    <button onclick="simulateChatGPT()">Simulate ChatGPT Product Response</button>
    <button onclick="clearConsole()">Clear Console</button>
    
    <div id="console"></div>

    <script>
        function log(message, type = 'info') {
            const consoleDiv = document.getElementById('console');
            const timestamp = new Date().toLocaleTimeString();
            const logEntry = document.createElement('div');
            logEntry.innerHTML = `<span style="color: #666;">[${timestamp}]</span> ${message}`;
            consoleDiv.appendChild(logEntry);
            consoleDiv.scrollTop = consoleDiv.scrollHeight;
        }

        function clearConsole() {
            document.getElementById('console').innerHTML = '';
        }

        function updateStatus(message, type = 'info') {
            const statusDiv = document.getElementById('status');
            statusDiv.innerHTML = `<div class="status ${type}">${message}</div>`;
        }

        function testExtension() {
            log('Testing extension communication...');
            
            // Check if chrome.runtime is available
            if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.sendMessage) {
                log('✓ Chrome runtime available', 'success');
                updateStatus('Chrome runtime is available', 'success');
                
                // Test sending a message
                const testPayload = {
                    source: 'test-extension',
                    raw_chatgpt_text: 'Test product: iPhone 15 Pro - ₹1,49,900 from Amazon India'
                };
                
                log(`Sending test payload: ${JSON.stringify(testPayload)}`);
                
                chrome.runtime.sendMessage({ 
                    type: 'QUEUE_INGEST', 
                    payload: testPayload
                }, (response) => {
                    if (chrome.runtime.lastError) {
                        log(`✗ Error: ${chrome.runtime.lastError.message}`, 'error');
                        updateStatus(`Extension error: ${chrome.runtime.lastError.message}`, 'error');
                    } else {
                        log(`✓ Message sent successfully: ${JSON.stringify(response)}`, 'success');
                        updateStatus('Extension communication working!', 'success');
                    }
                });
            } else {
                log('✗ Chrome runtime not available', 'error');
                updateStatus('Chrome runtime not available - extension may not be loaded', 'error');
            }
        }

        function simulateChatGPT() {
            log('Simulating ChatGPT product response...');
            
            // Simulate a ChatGPT-like response with product information
            const simulatedResponse = `
                Here are some great deals I found for you:
                
                📱 iPhone 15 Pro
                💰 Price: ₹1,49,900
                🏪 Available on: Amazon India
                ⭐ Rating: 4.5/5 (2,450 reviews)
                🚚 Free delivery on orders above ₹499
                
                💻 MacBook Air M2
                💰 Price: ₹1,14,900
                🏪 Available on: Flipkart
                ⭐ Rating: 4.7/5 (1,890 reviews)
                🚚 Free delivery
                
                These are excellent deals with great customer ratings!
            `;
            
            log(`Simulated response: ${simulatedResponse}`);
            
            // Check if extension can capture this
            if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.sendMessage) {
                const payload = {
                    source: 'chatgpt-extension-simulation',
                    raw_chatgpt_text: simulatedResponse,
                    heuristics: {
                        urls: [],
                        price_text: '₹1,49,900, ₹1,14,900',
                        avg_rating: 4.5,
                        num_ratings: 2450
                    }
                };
                
                log(`Sending simulated payload to extension...`);
                chrome.runtime.sendMessage({ 
                    type: 'QUEUE_INGEST', 
                    payload: payload
                }, (response) => {
                    if (chrome.runtime.lastError) {
                        log(`✗ Error sending simulated data: ${chrome.runtime.lastError.message}`, 'error');
                    } else {
                        log(`✓ Simulated data sent successfully: ${JSON.stringify(response)}`, 'success');
                    }
                });
            } else {
                log('Cannot send simulated data - extension not available', 'error');
            }
        }

        // Auto-test on page load
        window.addEventListener('load', () => {
            log('Page loaded, checking extension status...');
            setTimeout(testExtension, 1000);
        });
    </script>
</body>
</html>
    """
    return HTMLResponse(content=html_content)

# -------------------------
# STATIC FRONTEND
# -------------------------

# Mount static frontend at root AFTER ALL API routes are defined
app.mount("/", StaticFiles(directory="static", html=True), name="static")

# -------------------------
# Helper functions and additional APIs
# -------------------------

def _safe_float_from_text(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    try:
        # Keep digits and one dot
        cleaned = "".join(ch for ch in str(text) if (ch.isdigit() or ch == "."))
        return float(cleaned) if cleaned else None
    except Exception:
        return None

async def persist_product_entities_from_events(events: List[Dict[str, Any]], conversation_id: str, source: str, related_filename: str):
    global aws_session
    if aws_session is None:
        return {"saved": 0}

    def extract_entities() -> List[Dict[str, Any]]:
        entities: List[Dict[str, Any]] = []
        for ev in events:
            # Case 1: direct entity object under key 'v'
            if isinstance(ev, dict) and isinstance(ev.get("v"), dict):
                v = ev["v"]
                if v.get("type") == "product_entity":
                    entities.append(v)
                    continue
            # Case 2: patch list that appends root object and sets type
            if isinstance(ev, dict) and ev.get("o") == "patch" and isinstance(ev.get("v"), list):
                obj: Dict[str, Any] = {}
                has_type = False
                for p in ev["v"]:
                    if not isinstance(p, dict):
                        continue
                    path = p.get("p")
                    op = p.get("o")
                    val = p.get("v")
                    if path in ("", "/") and op == "append" and isinstance(val, dict):
                        obj.update(val)
                    if path == "/type" and op == "replace" and val == "product_entity":
                        obj["type"] = "product_entity"
                        has_type = True
                if has_type and obj:
                    entities.append(obj)
        return entities

    entities = extract_entities()
    if not entities:
        return {"saved": 0}

    saved = 0
    async with aws_session.client("s3", region_name=S3_REGION) as s3:
        for ent in entities:
            title = (
                (ent.get("product") or {}).get("title")
                or (ent.get("prompt_text") or "").split("\n")[0].strip()
                or "(product)"
            )
            product_id = (ent.get("product") or {}).get("id")
            merchant_default = ent.get("merchants") or (ent.get("product") or {}).get("provider")
            price_text = ent.get("price") or (ent.get("product") or {}).get("price")
            price_numeric = _safe_float_from_text(price_text)
            avg_rating = ent.get("rating")
            num_ratings = ent.get("num_reviews") or ent.get("reviews")
            raw_text = ent.get("prompt_text") or ent.get("alt") or ""

            extras = {"from_event_log": True, "event_log_filename": related_filename}

            # Generate content hash and object to store
            ent_json = json.dumps(ent, sort_keys=True, ensure_ascii=False)
            clicked_content_hash = hashlib.sha256(f"{conversation_id}|entity|{ent_json}".encode("utf-8")).hexdigest()
            captured_at = _now_iso()
            record = {
                "id": clicked_content_hash,
                "captured_at": captured_at,
                "source": source,
                "conversation_id": conversation_id or None,
                "product_id": product_id,
                "title": title,
                "product_object": json.loads(ent_json),
                "content_hash": clicked_content_hash,
            }
            key = _build_clicked_key(conversation_id, clicked_content_hash, captured_at)
            # Check duplicate
            try:
                await s3.head_object(Bucket=S3_BUCKET, Key=key)
                continue
            except Exception:
                pass
            await s3.put_object(
                Bucket=S3_BUCKET,
                Key=key,
                Body=json.dumps(record).encode("utf-8"),
                ContentType="application/json",
            )
            saved += 1
    return {"saved": saved}


@app.get("/api/products")
async def list_products(limit: int = 10, offset: int = 0):
    global aws_session
    if aws_session is None:
        raise HTTPException(503, "Storage not ready")
    items: List[Dict[str, Any]] = []
    try:
        async with aws_session.client("s3", region_name=S3_REGION) as s3:
            continuation: Optional[str] = None
            candidates: List[Dict[str, Any]] = []
            while True:
                kwargs = {"Bucket": S3_BUCKET, "Prefix": S3_CLICKED_PREFIX, "MaxKeys": 1000}
                if continuation:
                    kwargs["ContinuationToken"] = continuation
                resp = await s3.list_objects_v2(**kwargs)
                for obj in resp.get("Contents", []):
                    candidates.append(obj)
                if not resp.get("IsTruncated"):
                    break
                continuation = resp.get("NextContinuationToken")
                if len(candidates) >= offset + limit:
                    # We have enough to serve current page
                    break
            # Sort newest first by LastModified
            candidates.sort(key=lambda o: o.get("LastModified", datetime.min), reverse=True)
            page = candidates[offset: offset + limit]
            for obj in page:
                k = obj["Key"]
                body = await s3.get_object(Bucket=S3_BUCKET, Key=k)
                data = json.loads((await body["Body"].read()).decode("utf-8"))
                items.append(data)
        return {"ok": True, "count": len(items), "products": items}
    except Exception as e:
        raise HTTPException(500, str(e))

@app.get("/api/raw")
async def list_raw(limit: int = 10, offset: int = 0):
    global aws_session
    if aws_session is None:
        raise HTTPException(503, "Storage not ready")
    items: List[Dict[str, Any]] = []
    try:
        async with aws_session.client("s3", region_name=S3_REGION) as s3:
            continuation: Optional[str] = None
            candidates: List[Dict[str, Any]] = []
            while True:
                kwargs = {"Bucket": S3_BUCKET, "Prefix": S3_RAW_PREFIX, "MaxKeys": 1000}
                if continuation:
                    kwargs["ContinuationToken"] = continuation
                resp = await s3.list_objects_v2(**kwargs)
                for obj in resp.get("Contents", []):
                    candidates.append(obj)
                if not resp.get("IsTruncated"):
                    break
                continuation = resp.get("NextContinuationToken")
                if len(candidates) >= offset + limit:
                    break
            candidates.sort(key=lambda o: o.get("LastModified", datetime.min), reverse=True)
            page = candidates[offset: offset + limit]
            for obj in page:
                k = obj["Key"]
                body = await s3.get_object(Bucket=S3_BUCKET, Key=k)
                data = json.loads((await body["Body"].read()).decode("utf-8"))
                items.append(data)
        return {"ok": True, "count": len(items), "raw": items}
    except Exception as e:
        raise HTTPException(500, str(e))

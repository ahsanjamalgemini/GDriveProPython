import asyncio
import os
import base64
import time
from fastapi import FastAPI, WebSocket, Request
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from fpdf import FPDF
import uuid

app = FastAPI()

# Create necessary folders
os.makedirs("static", exist_ok=True)
os.makedirs("downloads", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

# Store active sessions
sessions = {}

@app.get("/")
async def get_index():
    if os.path.exists("index.html"):
        with open("index.html", "r") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Index.html not found</h1>")

@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    await websocket.accept()
    print(f"WebSocket Connected: {session_id}")
    sessions[session_id] = websocket
    try:
        while True:
            await websocket.receive_text()
    except Exception as e:
        print(f"WebSocket Error for {session_id}: {e}")
    finally:
        if session_id in sessions:
            del sessions[session_id]

async def send_log(session_id, message, progress):
    print(f"[{session_id}] {message} ({progress}%)")
    if session_id in sessions:
        try:
            await sessions[session_id].send_json({"type": "status", "message": message, "progress": progress})
        except: pass

async def send_frame(session_id, frame_b64):
    if session_id in sessions:
        try:
            await sessions[session_id].send_json({"type": "frame", "data": frame_b64})
        except: pass

@app.post("/convert")
async def convert(request: Request):
    data = await request.json()
    url = data.get("url")
    session_id = data.get("session_id")
    print(f"Received conversion request for {session_id}")
    asyncio.create_task(process_document(url, session_id))
    return {"status": "started"}

async def process_document(url, session_id):
    async with async_playwright() as p:
        browser = None
        try:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                viewport={'width': 1024, 'height': 1366},
                user_agent='Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1'
            )
            
            page = await context.new_page()
            await Stealth().apply_stealth_async(page)
            
            # Start Live View Stream IMMEDIATELY
            stop_stream = asyncio.Event()
            async def stream_frames():
                print(f"Stream started for {session_id}")
                while not stop_stream.is_set():
                    try:
                        screenshot = await page.screenshot(type="jpeg", quality=40)
                        b64 = base64.b64encode(screenshot).decode()
                        await send_frame(session_id, b64)
                        await asyncio.sleep(0.5)
                    except Exception as e:
                        print(f"Streaming error: {e}")
                        break
                print(f"Stream stopped for {session_id}")

            stream_task = asyncio.create_task(stream_frames())
            
            await send_log(session_id, "Engine Initialized. Navigating...", 10)
            # Use 'load' instead of 'networkidle' for faster response
            await page.goto(url, wait_until="load", timeout=60000)
            
            # Find the viewer or just scroll the body
            await send_log(session_id, "Visual extraction in progress...", 50)
            
            pdf = FPDF()
            captured_pages = 0
            
            for i in range(25): # Increased limit
                await asyncio.sleep(2)
                
                # Take a high quality screenshot of the page
                temp_img = f"temp_{session_id}_{i}.jpg"
                await page.screenshot(path=temp_img, type="jpeg", quality=95)
                
                pdf.add_page()
                # A4 aspect ratio 210x297. Calculate height to maintain aspect ratio
                pdf.image(temp_img, x=0, y=0, w=210)
                if os.path.exists(temp_img):
                    os.remove(temp_img)
                
                captured_pages += 1
                await send_log(session_id, f"Captured page {captured_pages}", 50 + (i * 2))
                
                # Scroll down
                await page.mouse.wheel(0, 1000)
                
                # Check for end of page
                at_bottom = await page.evaluate("window.scrollY + window.innerHeight >= document.body.scrollHeight - 100")
                if at_bottom:
                    break

            output_name = f"document_{uuid.uuid4()}.pdf"
            output_path = os.path.join("downloads", output_name)
            pdf.output(output_path)
            
            await send_log(session_id, "Finalizing High-End PDF...", 95)
            await asyncio.sleep(2)
            
            stop_stream.set()
            await stream_task
            await browser.close()
            
            await send_log(session_id, f"Complete! Powered by Ahsan Jamal Tech Firm", 100)
            if session_id in sessions:
                await sessions[session_id].send_json({"type": "download", "url": f"/download/{output_name}"})

        except Exception as e:
            if browser: await browser.close()
            print(f"Error: {e}")
            await send_log(session_id, f"Error: {str(e)}", 0)

@app.get("/download/{filename}")
async def download_file(filename: str):
    file_path = os.path.join("downloads", filename)
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return HTMLResponse(content="<h1>File not found</h1>", status_code=404)

if __name__ == "__main__":
    import uvicorn
    import os
    # Production port handling for Render/Railway
    port = int(os.environ.get("PORT", 3000))
    uvicorn.run(app, host="0.0.0.0", port=port)

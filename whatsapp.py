from dotenv import load_dotenv
from fastapi import APIRouter, Request, HTTPException, BackgroundTasks
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import requests
import json
import os
from datetime import datetime
import logging
from google.cloud import storage, speech_v1
from io import BytesIO
import google.generativeai as genai
import asyncio

load_dotenv()

router = APIRouter()

os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "accounts_key.json"

# Configuration
GCS_BUCKET_NAME = "acmevoice_rpg"
WHATSAPP_API_URL = "https://graph.facebook.com/v21.0"
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
ERP_API_KEY = os.getenv("ERP_API_KEY", "0be32338f97c702")
ERP_API_SECRET = os.getenv("ERP_API_SECRET", "6d07bfb2cf767c6")
ERP_API_BASE = os.getenv("ECOM_API_BASE", "https://acmevoice-acmeerp.m.erpnext.com")

# Configure Gemini
genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# WhatsApp ID to Email mapping (authorized users)
WA_EMAIL_MAPPING = {
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com",
    "+91 90000 00000": "user@example.com"
}

class WhatsAppWebhook(BaseModel):
    object: str
    entry: list


@router.get("/webhook")
async def verify_webhook(request: Request):
    """Verify WhatsApp webhook"""
    verify_token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if verify_token == os.getenv("WEBHOOK_VERIFY_TOKEN"):
        return PlainTextResponse(content=challenge)
    else:
        raise HTTPException(status_code=403, detail="Invalid verify token")


@router.post("/webhook")
async def webhook(request: Request, background_tasks: BackgroundTasks):
    """Handle incoming WhatsApp messages"""
    logger.info("📥 Incoming WhatsApp Payload")
    
    data = await request.json()
    webhook_data = WhatsAppWebhook(**data)
    
    if webhook_data.object != "whatsapp_business_account":
        return {"status": "ignored"}

    for entry in webhook_data.entry:
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
                
            for message in change.get("value", {}).get("messages", []):
                wa_id = message.get("from")
                message_type = message.get("type")
                
                # Normalize wa_id (remove +91 prefix if present)
                normalized_wa_id = wa_id.replace("+", "").replace("91", "", 1) if wa_id.startswith("+91") else wa_id.replace("91", "", 1) if wa_id.startswith("91") else wa_id
                
                # Check if user is authorized
                if normalized_wa_id not in WA_EMAIL_MAPPING:
                    send_message(wa_id, "❌ You are not authorized to use this service. Please contact admin.")
                    logger.warning(f"Unauthorized access attempt from: {wa_id}")
                    return {"status": "unauthorized"}
                
                # Handle text messages
                if message_type == "text":
                    text = message.get("text", {}).get("body", "").strip().lower()
                    
                    # Greeting / Start
                    if text in ["hi", "hello", "start", "complaint"]:
                        send_message(wa_id, "👋 Hello! Please send your complaint as an audio message.")
                        return {"status": "greeting"}
                    else:
                        send_message(wa_id, "Please send your complaint as an audio message.")
                        return {"status": "audio_requested"}
                
                # Handle audio messages
                if message_type == "audio":
                    media_id = message.get("audio", {}).get("id")
                    
                    # Acknowledge receipt
                    send_message(wa_id, "🎙️ Audio received! Processing your complaint...")
                    
                    # Process in background
                    background_tasks.add_task(
                        process_audio_complaint,
                        wa_id=wa_id,
                        normalized_wa_id=normalized_wa_id,
                        media_id=media_id
                    )
                    
                    return {"status": "audio_processing"}

    return {"status": "processed"}


async def process_audio_complaint(wa_id: str, normalized_wa_id: str, media_id: str):
    """Background task to process audio complaint"""
    try:
        logger.info(f"[{wa_id}] Starting audio processing for media_id: {media_id}")
        
        # Get user email
        user_email = WA_EMAIL_MAPPING.get(normalized_wa_id)
        
        if not user_email:
            logger.error(f"[{wa_id}] Email not found in mapping")
            send_message(wa_id, "❌ Your account is not registered. Please contact admin.")
            return
        
        # Step 1: Download and upload audio to GCS
        timestamp = datetime.utcnow().isoformat()
        gcs_audio_path = await upload_audio_to_gcs(media_id, normalized_wa_id, timestamp, user_email)
        logger.info(f"[{wa_id}] Audio uploaded to GCS: {gcs_audio_path}")
        
        # Step 2: Transcribe audio using Google Speech-to-Text
        transcript = await transcribe_audio(gcs_audio_path)
        
        if not transcript or transcript.strip() == "":
            send_message(wa_id, "❌ Could not transcribe your audio. Please record again clearly.")
            return
        
        logger.info(f"[{wa_id}] Transcription completed: {transcript[:100]}...")
        
        # Step 3: Process with Gemini to get summary and category
        gemini_result = await process_with_gemini(transcript)
        
        if not gemini_result:
            send_message(wa_id, "❌ Error processing your complaint. Please try recording again.")
            return
        
        summary = gemini_result.get("summary", "")
        category = gemini_result.get("category", "Miscellaneous")
        logger.info(f"[{wa_id}] Gemini analysis - Category: {category}")
        
        # Step 4: Generate complaint ID
        complaint_id = f"COMPLAINT-{normalized_wa_id}-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
        
        # Step 5: Send to ERPNext
        success = await send_to_erpnext(
            complaint_id=complaint_id,
            transcript=transcript,
            summary=summary,
            category=category,
            user_email=user_email,
            audio_url=gcs_audio_path
        )
        
        if success:
            # Send success message
            success_msg = (
                f"✅ Complaint registered successfully!\n\n"
                f"ID: {complaint_id}\n\n"
                f"Summary: {summary}\n\n"
                f"Category: {category}"
            )
            send_message(wa_id, success_msg)
            logger.info(f"[{wa_id}] Complaint registered successfully: {complaint_id}")
        else:
            send_message(wa_id, "❌ Failed to register complaint. Please try again later.")
        
    except Exception as e:
        logger.error(f"[{wa_id}] Error processing audio: {str(e)}", exc_info=True)
        send_message(wa_id, "❌ An error occurred. Please try recording your complaint again.")


async def upload_audio_to_gcs(media_id: str, wa_id: str, timestamp: str) -> str:
    """Download audio from WhatsApp and upload to GCS"""
    headers = {"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"}
    
    # Get media URL
    response = requests.get(f"{WHATSAPP_API_URL}/{media_id}", headers=headers)
    response.raise_for_status()
    media_url = response.json().get("url")
    
    # Download audio
    media_response = requests.get(media_url, headers=headers)
    audio_bytes = BytesIO(media_response.content)
    
    # Upload to GCS
    formatted_ts = timestamp.replace(":", "-").replace(".", "-")
    gcs_path = f"complaints/audio_{wa_id}_{formatted_ts}.ogg"
    
    storage_client = storage.Client()
    bucket = storage_client.bucket(GCS_BUCKET_NAME)
    blob = bucket.blob(gcs_path)
    blob.upload_from_file(audio_bytes, content_type="audio/ogg", rewind=True)
    
    # Upload metadata
    metadata = {
        "wa_id": wa_id,
        "timestamp": timestamp,
        "mail_id": WA_EMAIL_MAPPING.get(wa_id.replace("+", "").replace("91", "", 1))
    }
    metadata_path = f"complaints/metadata_{wa_id}_{formatted_ts}.json"
    metadata_blob = bucket.blob(metadata_path)
    metadata_blob.upload_from_string(json.dumps(metadata), content_type="application/json")
    
    return f"gs://{GCS_BUCKET_NAME}/{gcs_path}"


async def transcribe_audio(gcs_uri: str) -> str:
    """Transcribe audio using Google Cloud Speech-to-Text"""
    try:
        client = speech_v1.SpeechClient()
        
        audio = speech_v1.RecognitionAudio(uri=gcs_uri)
        config = speech_v1.RecognitionConfig(
            encoding=speech_v1.RecognitionConfig.AudioEncoding.OGG_ACME,
            sample_rate_hertz=16000,
            language_code="en-IN",
            alternative_language_codes=["hi-IN"],
            enable_automatic_punctuation=True,
        )
        
        # Use async long running recognize for better accuracy
        operation = client.long_running_recognize(config=config, audio=audio)
        
        # Wait for operation to complete (run in thread to avoid blocking)
        response = await asyncio.to_thread(operation.result, timeout=300)
        
        # Combine all transcripts
        transcript_parts = []
        for result in response.results:
            transcript_parts.append(result.alternatives[0].transcript)
        
        return " ".join(transcript_parts)
        
    except Exception as e:
        logger.error(f"Transcription error: {str(e)}", exc_info=True)
        return ""


async def process_with_gemini(transcript: str) -> dict:
    """Process transcript with Gemini to get summary and category"""
    try:
        model = genai.GenerativeModel('gemini-1.5-flash')
        
        prompt = f"""You are analyzing a complaint from a medical representative. 

Transcript: "{transcript}"

Analyze this complaint and provide:
1. A concise summary in 2-3 sentences
2. Categorize it into ONE of these categories: Product, Application, Marketing/Promotional, Miscellaneous

Choose the category that best fits the complaint. If it's about:
- Product quality, defects, or product-related issues → Product
- Mobile app, software, or technical application issues → Application  
- Marketing campaigns, promotional materials, or marketing support → Marketing/Promotional
- Everything else → Miscellaneous

Return ONLY valid JSON in this exact format with no additional text:
{{"summary": "your summary here", "category": "exact category name"}}"""

        response = await asyncio.to_thread(
            model.generate_content,
            prompt,
            generation_config=genai.types.GenerationConfig(
                temperature=0.3,
                candidate_count=1,
            )
        )
        
        # Parse JSON from response
        response_text = response.text.strip()
        
        # Remove markdown code blocks if present
        if response_text.startswith("```json"):
            response_text = response_text.replace("```json", "").replace("```", "").strip()
        elif response_text.startswith("```"):
            response_text = response_text.replace("```", "").strip()
        
        result = json.loads(response_text)
        
        # Validate category
        valid_categories = ["Product", "Application", "Marketing/Promotional", "Miscellaneous"]
        if result.get("category") not in valid_categories:
            result["category"] = "Miscellaneous"
        
        return result
        
    except Exception as e:
        logger.error(f"Gemini processing error: {str(e)}", exc_info=True)
        return None


async def send_to_erpnext(complaint_id: str, transcript: str, summary: str, 
                          category: str, user_email: str, audio_url: str) -> bool:
    """Send complaint to ERPNext"""
    try:
        # Prepare description with summary and transcript
        description = f"""Summary: {summary}

Category: {category}

Full Transcript:
{transcript}

Audio URL: {audio_url}"""
        
        payload = {
            "data": {
                "subject": complaint_id,
                "description": description.strip(),
                "status": "Open",
                "raised_by": user_email,
                "opening_date": datetime.utcnow().date().isoformat(),
                "priority": "Medium",
                "issue_type": category
            }
        }
        
        url = f"{ERP_API_BASE}/api/resource/Issue"
        
        headers = {
            "Authorization": f"token {ERP_API_KEY}:{ERP_API_SECRET}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        
        logger.info(f"[ERPNext] Sending complaint: {complaint_id}")
        logger.info(f"[ERPNext] Payload: {json.dumps(payload, indent=2)}")
        
        def _post():
            session = requests.Session()
            session.headers.update({"Expect": ""})
            resp = session.post(url, json=payload, headers=headers, timeout=15.0)
            resp.raise_for_status()
            return resp.json()
        
        response = await asyncio.to_thread(_post)
        
        logger.info(f"[ERPNext] Response: {response}")
        
        return response.get("data") is not None
        
    except Exception as e:
        logger.error(f"ERPNext API error: {str(e)}", exc_info=True)
        return False


def send_message(to: str, text: str):
    """Send WhatsApp text message"""
    try:
        headers = {
            "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text}
        }
        
        response = requests.post(
            f"{WHATSAPP_API_URL}/{PHONE_NUMBER_ID}/messages",
            headers=headers,
            json=payload,
            timeout=10
        )
        
        logger.info(f"[WhatsApp] Message sent to {to}: {response.status_code}")
        response.raise_for_status()
        
    except Exception as e:
        logger.error(f"Error sending message: {str(e)}", exc_info=True)
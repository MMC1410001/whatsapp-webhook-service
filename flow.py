

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from base64 import b64decode, b64encode
from cryptography.hazmat.primitives.asymmetric.padding import OAEP, MGF1
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend
import json
import os
from fastapi.responses import JSONResponse





router = APIRouter()

# --- Decrypt incoming request ---
def decrypt_request(encrypted_flow_data_b64, encrypted_aes_key_b64, initial_vector_b64):
    flow_data = b64decode(encrypted_flow_data_b64)
    iv = b64decode(initial_vector_b64)
    encrypted_aes_key = b64decode(encrypted_aes_key_b64)

    PRIVATE_KEY_PATH = os.getenv("PRIVATE_KEY_PATH")
    PRIVATE_KEY_PASSWORD = os.getenv("PRIVATE_KEY_PASSWORD", "")

    with open(PRIVATE_KEY_PATH, "rb") as key_file:
        private_key = load_pem_private_key(
            key_file.read(),
            password=PRIVATE_KEY_PASSWORD.encode("utf-8") if PRIVATE_KEY_PASSWORD else None,
            backend=default_backend()
        )

    aes_key = private_key.decrypt(
        encrypted_aes_key,
        OAEP(
            mgf=MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        )
    )

    encrypted_body = flow_data[:-16]
    tag = flow_data[-16:]

    decryptor = Cipher(algorithms.AES(aes_key), modes.GCM(iv, tag)).decryptor()
    decrypted_bytes = decryptor.update(encrypted_body) + decryptor.finalize()
    decrypted_data = json.loads(decrypted_bytes.decode("utf-8"))

    return decrypted_data, aes_key, iv

# --- Encrypt outgoing response ---
def encrypt_response(response: dict, aes_key: bytes, iv: bytes) -> str:
    flipped_iv = bytearray([b ^ 0xFF for b in iv])
    encryptor = Cipher(algorithms.AES(aes_key), modes.GCM(bytes(flipped_iv))).encryptor()

    plaintext = json.dumps(response).encode("utf-8")
    encrypted = encryptor.update(plaintext) + encryptor.finalize()
    return b64encode(encrypted + encryptor.tag).decode("utf-8")

# --- Endpoint route ---
@router.get("/flow")
async def flow_health_check():
    return JSONResponse(content={"status": "ok"})

@router.post("/flow")
async def flow_handler(request: Request):

    try:
        body = await request.json()
        print("📥 RAW Flow Payload:", json.dumps(body, indent=2))

        decrypted_data, aes_key, iv = decrypt_request(
            body["encrypted_flow_data"],
            body["encrypted_aes_key"],
            body["initial_vector"]
        )

        print("✅ Decrypted Flow Body:", json.dumps(decrypted_data, indent=2))

        action = decrypted_data.get("action")
        flow_token = decrypted_data.get("flow_token")
        payload_data = decrypted_data.get("data", {})

        print("🧠 Flow Action:", action)
        print("🔑 Flow Token:", flow_token)
        print("📦 Flow Data Payload:", json.dumps(payload_data, indent=2))


        action = decrypted_data.get("action")
        flow_token = decrypted_data.get("flow_token")
        payload_data = decrypted_data.get("data", {})

        # ✅ Handle health check ping
        if action == "ping":
            response = {"data": {"status": "active"}}
            encrypted = encrypt_response(response, aes_key, iv)
            return PlainTextResponse(encrypted, media_type="text/plain")

      
        if action == "INIT":
            print("🚀 INIT Triggered")

            # Optional: preload any screen-specific data
            user_data = {
                "flow_token": flow_token,
                "welcome_message": "Hi! Please select product and region"
            }

            response = {
                "version": "3.0",
                "screen": "RECOMMEND",  # replace with your screen ID if different
                "data": user_data
            }

            encrypted = encrypt_response(response, aes_key, iv)
            return PlainTextResponse(encrypted, media_type="text/plain")


        elif action == "data_exchange":
            print("📨 Data Exchange Triggered")
            print("📦 Submitted Payload:", json.dumps(payload_data, indent=2))

            # Extract product and region fields from form
            product = payload_data.get("screen_0_Choose_one_0", "")
            region = payload_data.get("screen_0_Select_One__1", "")

            if not product or not region:
                print("❗ Missing product or region in form data")

            # ✅ Store this info to DB or session
            # Example:
            # from mongodb_handler import MongoDBHandler
            # mongo = MongoDBHandler()
            # mongo.store_temp_metadata(flow_token, {
            #     "product": product,
            #     "region": region
            # })

            # Optional: thank user or continue to next screen
            response = {
                "version": "3.0",
                "screen": "SUCCESS",  # or next screen
                "data": {
                    "extension_message_response": {
                        "params": {
                            "product": product,
                            "region": region,
                            "flow_token": flow_token
                        }
                    }
                }
            }

            encrypted = encrypt_response(response, aes_key, iv)
            return PlainTextResponse(encrypted, media_type="text/plain")



    except Exception as e:
        print("Flow decryption failed:", e)
        return PlainTextResponse("", status_code=421)

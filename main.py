import json
import os
import configparser
from typing import Dict, Any, Optional

from fastapi import FastAPI, Request, BackgroundTasks
from pydantic import BaseModel
import uvicorn
import httpx

# Configuration
config = configparser.ConfigParser()
config.read('config.ini')

CLIENT_ID = config['BITRIX'].get('CLIENT_ID', '')
CLIENT_SECRET = config['BITRIX'].get('CLIENT_SECRET', '')
APP_URL = config['BITRIX'].get('APP_URL', '')

ONEC_URL = config['ONEC'].get('URL', '')
ONEC_AUTH_HEADER = config['ONEC'].get('AUTH_HEADER', '')

# File to store tokens
TOKEN_FILE = "tokens.json"

app = FastAPI()

# --- Token Management ---

def load_tokens() -> Dict[str, Any]:
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r") as f:
            return json.load(f)
    return {}

def save_tokens(tokens: Dict[str, Any]):
    with open(TOKEN_FILE, "w") as f:
        json.dump(tokens, f, indent=4)

async def refresh_access_token(current_tokens: Dict[str, Any]) -> str:
    """
    Refreshes the OAuth access token if needed.
    """
    refresh_token = current_tokens.get("refresh_token")
    if not refresh_token:
        print("No refresh token available.")
        return ""

    url = "https://oauth.bitrix.info/oauth/token/"
    params = {
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "refresh_token": refresh_token,
    }

    async with httpx.AsyncClient() as client:
        response = await client.get(url, params=params)
        
    if response.status_code == 200:
        data = response.json()
        # Update tokens
        new_tokens = {
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "member_id": current_tokens.get("member_id"), # Keep portal ID
            "domain": current_tokens.get("domain") or "bitrix24.com" # Fallback
        }
        save_tokens(new_tokens)
        return new_tokens["access_token"]
    else:
        print(f"Failed to refresh token: {response.text}")
        return ""

def get_valid_access_token():
    tokens = load_tokens()
    # In a real app, check expiration. For simplicity, we just return stored or refresh if fails.
    # A robust implementation tracks expiration time.
    return tokens.get("access_token"), tokens

# --- 1C Integration Logic (Adapted from app.py) ---

async def send_to_1c(payload: Dict[str, Any]) -> str:
    # Use config values
    url = ONEC_URL
    headers = {
        "Content-Type": "application/json",
        "Authorization": ONEC_AUTH_HEADER,
    }
    
    # Logic: Only use what is passed in payload
    final_payload = payload

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, json=final_payload, headers=headers, timeout=15.0)
            status_code = response.status_code
            response_body = response.text
            
            if status_code < 400:
                return f"Success (Status: {status_code}): {response_body}"
            else:
                 # Try to parse JSON error
                try:
                    json_body = response.json()
                    parsed_error = json.dumps(json_body, ensure_ascii=False)
                    return f"Error (Status: {status_code}): {parsed_error}"
                except json.JSONDecodeError:
                    # If not JSON (e.g. IIS HTML error page), just return status code to avoid spamming timeline
                    return f"Error (Status: {status_code})"
                    
        except httpx.RequestError as e:
            return f"Connection Error: {str(e)}"
        except Exception as e:
            return f"Process Error: {str(e)}"

# --- Bitrix API Helpers ---

async def call_bitrix_method(method: str, params: Dict[str, Any], tokens: Dict[str, Any]):
    domain = tokens.get("domain", "bitrix24.com")
    # If domain doesn't have protocol, assume https
    if not domain.startswith("http"):
        domain = f"https://{domain}"
        
    url = f"{domain}/rest/{method}"
    params["auth"] = tokens["access_token"]

    async with httpx.AsyncClient() as client:
        response = await client.post(url, json=params)
        
    if response.status_code == 401: # Unauthorized, try refresh
        new_token = await refresh_access_token(tokens)
        if new_token:
            params["auth"] = new_token
            async with httpx.AsyncClient() as client:
                response = await client.post(url, json=params)
    
    return response.json()

async def add_timeline_comment(entity_id: int, entity_type: str, message: str, tokens: Dict[str, Any]):
    # Determine type ID based on text
    type_id = 2 # Deal by default
    if entity_type.lower() == 'lead':
        type_id = 1
    elif entity_type.lower() == 'deal':
        type_id = 2

    # Using crm.timeline.comment.add
    # Note: ENTITY_TYPE in this method expects 'deal', 'lead', etc. strings, not IDs usually.
    # Let's verify documentation standard: usually 'deal', 'lead'.
    
    params = {
        "fields": {
            "ENTITY_ID": entity_id,
            "ENTITY_TYPE": entity_type.lower(),
            "COMMENT": message
        }
    }
    await call_bitrix_method("crm.timeline.comment.add", params, tokens)

async def register_robot(tokens: Dict[str, Any]):
    """
    Registers the custom robot in Bitrix24.
    """
    params = {
        "CODE": "1c_sender_robot",
        "HANDLER": f"{APP_URL}/robot",
        "AUTH_USER_ID": 0,
        "USE_SUBSCRIPTION": "N", # "N" means we finish immediately. "Y" would wait for callback. Since 1C call is fast, N is okay? 
                                 # Actually, since it's an external call, "Y" is safer to avoid timeouts, but "N" is simpler if < 10s.
                                 # Given 1C timeout is 15s in app.py, let's use background task and update timeline separately.
                                 # Bitrix robot expects immediate response if USE_SUBSCRIPTION=N.
        "NAME": "Отправка в 1С (Local App)",
        "DESCRIPTION": "Отправляет параметры в 1С и записывает ответ в таймлайн",
        "PROPERTIES": {
            "parameters": {
                "Name": "Параметры (Имя: Значение)",
                "Type": "text",
                "Required": "Y",
                "Multiple": "N"
            }
        },
        "RETURN_PROPERTIES": {
             "status": {
                 "Name": "Статус отправки",
                 "Type": "string"
             }
        }
    }
    result = await call_bitrix_method("bizproc.activity.add", params, tokens)
    print(f"Robot registration result: {result}")

# --- Endpoints ---

@app.post("/install")
async def install(request: Request):
    """
    Initial installation endpoint called by Bitrix24.
    """
    form_data = await request.form()
    
    # Extract auth data
    access_token = form_data.get("AUTH_ID") or form_data.get("auth[access_token]")
    refresh_token = form_data.get("REFRESH_ID") or form_data.get("auth[refresh_token]")
    member_id = form_data.get("member_id") or form_data.get("auth[member_id]")
    domain = form_data.get("auth[domain]") # Usually passed in query or form
    application_token = form_data.get("auth[application_token]")
    
    if not domain:
        # Try to get from referrer or query param 'DOMAIN'
        domain = request.query_params.get("DOMAIN")

    tokens = {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "member_id": member_id,
        "domain": domain,
        "application_token": application_token
    }
    save_tokens(tokens)

    # Register the robot immediately
    if access_token:
        # We need a background task or just await here since install can take a moment
        await register_robot(tokens)

    return {"status": "installed"}

@app.post("/robot")
async def robot_handler(request: Request, background_tasks: BackgroundTasks):
    """
    Handler for the custom robot.
    """
    form_data = await request.form()
    
    # Log incoming request
    print("\n--- INCOMING ROBOT REQUEST ---")
    data_dict = dict(form_data)
    print(data_dict)
    print("------------------------------\n")
    
    # --- Security Check ---
    saved_tokens = load_tokens()
    
    # 1. Check application_token
    incoming_app_token = data_dict.get("auth[application_token]")
    required_app_token = saved_tokens.get("application_token")
    
    if required_app_token and incoming_app_token != required_app_token:
        print(f"SECURITY ALERT: Invalid application_token. Expected {required_app_token}, got {incoming_app_token}")
        return {"result": False, "error": "Invalid application_token"}

    # 2. Check member_id (Portal ID)
    incoming_member_id = data_dict.get("auth[member_id]")
    required_member_id = saved_tokens.get("member_id")
    
    if required_member_id and incoming_member_id != required_member_id:
        print(f"SECURITY ALERT: Invalid member_id. Expected {required_member_id}, got {incoming_member_id}")
        return {"result": False, "error": "Invalid member_id"}

    # 3. Check domain (optional but recommended)
    # Bitrix passes domain in 'auth[domain]'
    incoming_domain = data_dict.get("auth[domain]")
    required_domain = saved_tokens.get("domain")
    
    # Sometimes domain might have protocol or not, simple containment check or exact match
    if required_domain and incoming_domain and incoming_domain not in required_domain and required_domain not in incoming_domain:
         print(f"SECURITY ALERT: Domain mismatch. Expected {required_domain}, got {incoming_domain}")
         # Not failing hard here as domain formats can vary (http/https), but logging it.
         # return {"result": False, "error": "Invalid domain"}
    
    # --- End Security Check ---
    
    # Check if this is the "install" verification check or actual run
    if "event_token" not in form_data and "properties[parameters]" not in form_data:
         # Sometimes Bitrix pings the handler to check existence
        return {"result": True}

    # Extract properties
    # Bitrix sends properties like properties[parameters]
    raw_params = form_data.get("properties[parameters]") or ""
    
    # Context info to write back to timeline
    # We need to know which entity invoked this. 
    # Usually passed in `document_id`. Format: ['crm', 'CCrmDocumentDeal', 'DEAL_123']
    document_id = form_data.get("document_id[2]") # The ID part e.g., DEAL_123
    document_type = form_data.get("document_type[2]") # e.g., DEAL
    
    # Robust extraction of Entity ID and Type
    entity_id = 0
    entity_type = "deal"
    
    # document_id comes as array: [module, entity_class, ID_STRING]
    # e.g. document_id[0]=crm, document_id[1]=CCrmDocumentDeal, document_id[2]=DEAL_555
    doc_id_raw = form_data.get("document_id[2]")
    
    if doc_id_raw:
        if "DEAL_" in doc_id_raw:
            entity_type = "deal"
            entity_id = int(doc_id_raw.replace("DEAL_", ""))
        elif "LEAD_" in doc_id_raw:
            entity_type = "lead"
            entity_id = int(doc_id_raw.replace("LEAD_", ""))
    
    # Parse parameters
    payload = {}
    for line in raw_params.split('\n'):
        if ':' in line:
            key, value = line.split(':', 1)
            payload[key.strip()] = value.strip()

    # Process in background to respond quickly to Bitrix
    background_tasks.add_task(process_1c_integration, payload, entity_id, entity_type)

    return {"result": True}

async def process_1c_integration(payload: Dict[str, Any], entity_id: int, entity_type: str):
    tokens = load_tokens()
    
    # 1. Send to 1C
    result_text = await send_to_1c(payload)
    
    # 2. Write to Timeline
    if entity_id > 0:
        await add_timeline_comment(entity_id, entity_type, f"1C Integration Result:\n{result_text}", tokens)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)

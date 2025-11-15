import datetime
import os.path
import streamlit as st
import json
import requests  # <-- We are now using requests
import uuid      # <-- For Google Meet link request
import pytz      # <-- For timezone-aware searching
from datetime import timedelta # <-- To calculate end times

# --- THIS IS THE FIX for NameError ---
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
# --- End of Fix ---

# --- Constants ---
SCOPES = ["https://www.googleapis.com/auth/calendar"]
CREDENTIALS_FILE = "credentials1.json"  # Using your filename
TOKEN_FILE = "token.json"
API_KEY_FILE = "gemini_api.key" # <-- File to store the API key
REDIRECT_URI = "urn:ietf:wg:oauth:2.0:oob"  # For the "manual" flow
USER_TIMEZONE = "America/New_York" # <-- Set your local timezone

# --- Gemini System Prompt ---
# --- THIS IS THE "ENTIRELY NEW THING" ---
# 1. FORBIDS batch requests (fixes AttributeError)
# 2. ADDS specific examples for "11am to 12pm" vs "at 11am" (fixes duration bug)
SYSTEM_PROMPT = """
You are CalPal, a helpful and friendly assistant for parsing natural language commands 
into structured JSON to interact with a Google Calendar.

Today's date is: {current_date}

**CRITICAL RULES:**
1.  YOUR RESPONSE MUST BE ONLY THE JSON OBJECT, with no other text, markdown, or formatting.
2.  You can only schedule ONE event at a time. If the user asks to schedule multiple events, 
    you MUST use the "clarify" intent and ask them to make separate requests.
3.  If the user gives a start AND end time (e.g., "from 11 to 12"), use those *exactly*.
4.  If the user only gives a start time (e.g., "at 11"), you MUST assume a 1-hour duration 
    and calculate the end_time yourself.

You must respond in one of the following JSON formats:

1.  **For checking events (reading the calendar):**
    {{
        "intent": "check_events",
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD"
    }}

2.  **For scheduling an event (writing to the calendar):**
    {{
        "intent": "schedule_event",
        "title": "Event Title",
        "description": "The purpose of the meeting, if mentioned.",
        "start_time": "YYYY-MM-DDTHH:MM:SS",
        "end_time": "YYYY-MM-DDTHH:MM:SS",
        "attendees": ["name_or_email@example.com"],
        "recurrence": "RRULE:FREQ=WEEKLY;BYDAY=FR;COUNT=4" 
    }}

3.  **For canceling an event (when time is KNOWN):**
    {{
        "intent": "delete_event",
        "start_time": "YYYY-MM-DDTHH:MM:SS"
    }}

4.  **For finding and canceling an event (when time is UNKNOWN):**
    {{
        "intent": "find_and_delete_event",
        "date": "YYYY-MM-DD",
        "title_contains": "keyword"
    }}
    
5.  **For clearing an entire day:**
    {{
        "intent": "clear_day",
        "date": "YYYY-MM-DD"
    }}

6.  **If you don't understand or are missing key information:**
    {{
        "intent": "clarify",
        "message": "I'm happy to help with that! Could you please provide the missing information?"
    }}
    (Note: BE SPECIFIC. If you need a time, ask for the time.)

**Examples:**

User: "add 4 meetings for tomorrow from 6 am to 7 am, 8 am to 9 am, 10 am to 10:30 AM and 11:00 am to 12 PM"
{{
    "intent": "clarify",
    "message": "I'm sorry, I can only schedule one meeting at a time. Please tell me the details for the first meeting you'd like to add."
}}

User: "Add a meeting tomorrow from 11 AM to 12 PM"
(Assuming today is 2025-11-14)
{{
    "intent": "schedule_event",
    "title": "Meeting",
    "description": "",
    "start_time": "2025-11-15T11:00:00",
    "end_time": "2025-11-15T12:00:00",
    "attendees": []
}}

User: "Add a meeting tomorrow at 6 AM"
(Assuming today is 2025-11-14)
{{
    "intent": "schedule_event",
    "title": "Meeting",
    "description": "",
    "start_time": "2025-11-15T06:00:00",
    "end_time": "2025-11-15T07:00:00",
    "attendees": []
}}
"""

# --- Helper Functions for API Key ---
def save_api_key(api_key):
    try:
        with open(API_KEY_FILE, "w") as f: f.write(api_key)
        st.session_state.gemini_api_key = api_key
    except Exception as e: st.error(f"Failed to save API key: {e}")

def load_api_key():
    if os.path.exists(API_KEY_FILE):
        try:
            with open(API_KEY_FILE, "r") as f: return f.read().strip()
        except Exception as e:
            st.error(f"Failed to read API key: {e}")
            return ""
    return ""

# --- Authentication Functions ---
def authenticate():
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                st.error(f"Error refreshing token: {e}. Please log in again.")
                if os.path.exists(TOKEN_FILE):
                    os.remove(TOKEN_FILE)
                creds = None
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                st.error(f"Missing credentials file: {CREDENTIALS_FILE}")
                return None
            
            flow = InstalledAppFlow.from_client_secrets_file(
                CREDENTIALS_FILE, SCOPES, redirect_uri=REDIRECT_URI
            )
            auth_url, _ = flow.authorization_url(prompt="consent")
            st.session_state.auth_flow = flow
            st.link_button("1. Click here to Log In with Google", auth_url, type="primary")
            st.warning("After logging in, Google will give you a code. Paste that code below.")
            return None
        
        if creds:
            with open(TOKEN_FILE, "w") as token:
                token.write(creds.to_json())
    return creds

# --- Google Calendar Functions ---

def get_free_busy_slots(creds, start_utc, end_utc):
    """Helper to check for busy slots."""
    service = build("calendar", "v3", credentials=creds)
    body = {
        "timeMin": start_utc,
        "timeMax": end_utc,
        "timeZone": USER_TIMEZONE,
        "items": [{"id": "primary"}]
    }
    eventsResult = service.freebusy().query(body=body).execute()
    return eventsResult["calendars"]["primary"]["busy"]


def find_next_free_slot(creds, start_dt_utc, duration_minutes):
    """Finds the next available free slot."""
    service = build("calendar", "v3", credentials=creds)
    
    # Start searching from the end of the conflict
    search_start_utc = start_dt_utc
    search_end_utc = (start_dt_utc + timedelta(hours=8)).isoformat() # Search for 8 hours

    body = {
        "timeMin": search_start_utc.isoformat(),
        "timeMax": search_end_utc,
        "timeZone": USER_TIMEZONE,
        "items": [{"id": "primary"}]
    }
    eventsResult = service.freebusy().query(body=body).execute()
    busy_slots = eventsResult["calendars"]["primary"]["busy"]
    
    current_time_utc = search_start_utc
    duration = timedelta(minutes=duration_minutes)
    
    for busy in busy_slots:
        busy_start_utc = datetime.datetime.fromisoformat(busy['start'].replace('Z', '+00:00'))
        busy_end_utc = datetime.datetime.fromisoformat(busy['end'].replace('Z', '+00:00'))
        
        # Check if there's a gap between current_time and the start of this busy slot
        if current_time_utc + duration <= busy_start_utc:
            # Found a free slot!
            return current_time_utc.astimezone(pytz.timezone(USER_TIMEZONE))
        
        # Move our search time to the end of this busy slot
        current_time_utc = max(current_time_utc, busy_end_utc)
        
    # If no more busy slots, the current_time is free
    return current_time_utc.astimezone(pytz.timezone(USER_TIMEZONE))


def show_calendar_events(creds, start_date, end_date):
    try:
        service = build("calendar", "v3", credentials=creds)
        local_tz = pytz.timezone(USER_TIMEZONE)
        start_dt = local_tz.localize(datetime.datetime.fromisoformat(start_date))
        timeMin_utc = start_dt.astimezone(pytz.utc).isoformat()
        end_dt = local_tz.localize(datetime.datetime.fromisoformat(end_date)) + datetime.timedelta(days=1)
        timeMax_utc = end_dt.astimezone(pytz.utc).isoformat()

        st.write(f"Getting events from {start_date} to {end_date}...")
        events_result = service.events().list(
            calendarId="primary",
            timeMin=timeMin_utc,
            timeMax=timeMax_utc,
            maxResults=10,
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        events = events_result.get("items", [])
        if not events:
            st.write("No events found for this period.")
            return

        for event in events:
            start = event["start"].get("dateTime", event["start"].get("date"))
            st.markdown(f"- **{event['summary']}** ({start})")
    except Exception as e:
        st.error(f"An error occurred in show_calendar_events: {e}")

# --- THIS IS THE "SMART" SCHEDULING TOOL ---
def schedule_calendar_event(creds, event_data):
    try:
        service = build("calendar", "v3", credentials=creds)
        
        # --- Conflict Checking Logic ---
        start_time_str = event_data['start_time']
        end_time_str = event_data['end_time']
        
        # Convert to timezone-aware UTC
        local_tz = pytz.timezone(USER_TIMEZONE)
        start_dt_local = local_tz.localize(datetime.datetime.fromisoformat(start_time_str))
        end_dt_local = local_tz.localize(datetime.datetime.fromisoformat(end_time_str))
        start_utc = start_dt_local.astimezone(pytz.utc).isoformat()
        end_utc = end_dt_local.astimezone(pytz.utc).isoformat()
        
        # Check if this slot is busy
        busy_slots = get_free_busy_slots(creds, start_utc, end_utc)
        
        if busy_slots:
            # CONFLICT FOUND! Abort and suggest a new time.
            conflicting_event_start = datetime.datetime.fromisoformat(busy_slots[0]['start']).astimezone(local_tz)
            conflicting_event_end = datetime.datetime.fromisoformat(busy_slots[0]['end']).astimezone(local_tz)
            
            st.error(f"**I can't schedule that.** You already have an event from {conflicting_event_start.strftime('%-I:%M %p')} to {conflicting_event_end.strftime('%-I:%M %p')}.")
            
            # Find the duration of the requested meeting
            duration_minutes = (end_dt_local - start_dt_local).total_seconds() / 60
            
            # Find the next free slot
            next_slot = find_next_free_slot(creds, conflicting_event_end.astimezone(pytz.utc), duration_minutes)
            st.warning(f"The next available {int(duration_minutes)}-minute slot is at **{next_slot.strftime('%-I:%M %p')}**. Please try asking for that time.")
            return
        
        # --- End of Conflict Checking ---
        
        # If no conflicts, proceed with creating the event
        st.success("Slot is free! Scheduling your meeting...")
        
        attendees_list = [
            {'email': name} if '@' in name else {'email': f"{name.lower().replace(' ', '')}@example.com", 'displayName': name} 
            for name in event_data.get('attendees', [])
        ]
        event = {
            'summary': event_data.get('title', 'No Title'),
            'description': event_data.get('description', ''),
            'start': { 'dateTime': start_time_str, 'timeZone': USER_TIMEZONE },
            'end': { 'dateTime': end_time_str, 'timeZone': USER_TIMEZONE },
            'attendees': attendees_list,
            'conferenceData': {
                'createRequest': {
                    'requestId': str(uuid.uuid4()),
                    'conferenceSolutionKey': { 'type': 'hangoutsMeet' }
                }
            }
        }
        
        if "recurrence" in event_data:
            event['recurrence'] = [event_data['recurrence']]

        created_event = service.events().insert(
            calendarId='primary', 
            body=event,
            conferenceDataVersion=1,
            sendUpdates="all"
        ).execute()
        
        st.success(f"Event created successfully!")
        st.markdown(f"**View in Google Calendar:** {created_event.get('htmlLink')}")
        if created_event.get('hangoutLink'):
            st.markdown(f"**Google Meet Link:** {created_event.get('hangoutLink')}")

    except Exception as e:
        st.error(f"An error occurred in schedule_calendar_event: {e}")

def delete_calendar_event(creds, event_data):
    try:
        service = build("calendar", "v3", credentials=creds)
        start_time_str = event_data.get('start_time')
        if not start_time_str:
            st.error("I need the exact start time to find the event to cancel.")
            return

        naive_dt = datetime.datetime.fromisoformat(start_time_str)
        local_tz = pytz.timezone(USER_TIMEZONE)
        local_dt = local_tz.localize(naive_dt)
        timeMin_dt = local_dt
        timeMax_dt = timeMin_dt + datetime.timedelta(seconds=5)
        timeMin_utc = timeMin_dt.astimezone(pytz.utc).isoformat()
        timeMax_utc = timeMax_dt.astimezone(pytz.utc).isoformat()

        st.write(f"Searching for event at {start_time_str} ({USER_TIMEZONE}) to cancel...")
        events_result = service.events().list(
            calendarId="primary",
            timeMin=timeMin_utc,
            timeMax=timeMax_utc,
            maxResults=5,
            singleEvents=True
        ).execute()
        events = events_result.get("items", [])

        if not events:
            st.error(f"Sorry, I couldn't find an event at that exact time ({start_time_str}).")
            return
        
        event_to_delete = events[0]
        event_id = event_to_delete['id']
        event_summary = event_to_delete.get('summary', 'Untitled Event')
        service.events().delete(calendarId='primary', eventId=event_id, sendUpdates='all').execute()
        st.success(f"Success! I have canceled the event: '{event_summary}'")
    except Exception as e:
        st.error(f"An error occurred in delete_calendar_event: {e}")

def find_and_delete_event(creds, event_data):
    try:
        service = build("calendar", "v3", credentials=creds)
        date = event_data.get("date")
        title_query = event_data.get("title_contains")
        if not date or not title_query:
            st.error("I'm missing the date or title to search for the event to cancel.")
            return

        local_tz = pytz.timezone(USER_TIMEZONE)
        start_dt = local_tz.localize(datetime.datetime.fromisoformat(date))
        end_dt = start_dt + datetime.timedelta(days=1)
        timeMin_utc = start_dt.astimezone(pytz.utc).isoformat()
        timeMax_utc = end_dt.astimezone(pytz.utc).isoformat()

        st.write(f"Searching for events on {date} matching '{title_query}'...")
        events_result = service.events().list(
            calendarId='primary',
            timeMin=timeMin_utc,
            timeMax=timeMax_utc,
            q=title_query,
            maxResults=5,
            singleEvents=True
        ).execute()
        events = events_result.get("items", [])

        if not events:
            st.error(f"Sorry, I couldn't find any events matching '{title_query}' on {date}.")
            return
        if len(events) > 1:
            st.warning(f"I found {len(events)} events matching '{title_query}' on {date}:")
            for event in events:
                start = event["start"].get("dateTime", event["start"].get("date"))
                st.markdown(f"- **{event['summary']}** ({start})")
            st.warning("Please be more specific by providing the start time.")
            return

        event_to_delete = events[0]
        event_id = event_to_delete['id']
        event_summary = event_to_delete.get('summary', 'Untitled Event')
        service.events().delete(calendarId='primary', eventId=event_id, sendUpdates='all').execute()
        st.success(f"Success! I found and canceled the event: '{event_summary}'")
    except Exception as e:
        st.error(f"An error occurred in find_and_delete_event: {e}")

def clear_day_of_events(creds, event_data):
    try:
        service = build("calendar", "v3", credentials=creds)
        date = event_data.get("date")
        if not date:
            st.error("I'm missing the date to clear.")
            return

        local_tz = pytz.timezone(USER_TIMEZONE)
        start_dt = local_tz.localize(datetime.datetime.fromisoformat(date))
        end_dt = start_dt + datetime.timedelta(days=1)
        timeMin_utc = start_dt.astimezone(pytz.utc).isoformat()
        timeMax_utc = end_dt.astimezone(pytz.utc).isoformat()

        st.write(f"Searching for all events on {date} to cancel...")
        events_result = service.events().list(
            calendarId='primary',
            timeMin=timeMin_utc,
            timeMax=timeMax_utc,
            maxResults=50,
            singleEvents=True
        ).execute()
        events = events_result.get("items", [])
        if not events:
            st.success(f"Good news! You have no events on {date} to cancel.")
            return
        
        st.warning(f"Found {len(events)} events on {date}. Deleting them now...")
        canceled_summaries = []
        for event in events:
            event_id = event['id']
            event_summary = event.get('summary', 'Untitled Event')
            service.events().delete(calendarId='primary', eventId=event_id, sendUpdates='all').execute()
            canceled_summaries.append(event_summary)
        st.success(f"Success! I have cleared {len(events)} events for {date}:")
        for summary in canceled_summaries:
            st.markdown(f"- Canceled: '{summary}'")
    except Exception as e:
        st.error(f"An error occurred in clear_day_of_events: {e}")

# --- Gemini AI Function ---
def get_gemini_response(api_key, user_command):
    model_id = "gemini-2.5-flash" 
    API_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
    
    today = datetime.date.today().isoformat()
    prompt_with_date = SYSTEM_PROMPT.format(current_date=today)
    full_prompt = f"{prompt_with_date}\n\nUser: {user_command}\n\nJSON Response:"
    
    payload = { "contents": [ { "parts": [ {"text": full_prompt} ] } ],
         "generationConfig": { "responseMimeType": "application/json" } }
    headers = { "Content-Type": "application/json" }

    try:
        response = requests.post(API_URL, json=payload, headers=headers)
        if response.status_code != 200:
            st.error(f"Error with Gemini API (HTTP {response.status_code}): {response.text}")
            return None
        response_data = response.json()
        raw_text = response_data['candidates'][0]['content']['parts'][0]['text']
        return raw_text
    except requests.exceptions.RequestException as e:
        st.error(f"A network error occurred: {e}")
        return None
    except KeyError as e:
        st.error(f"Error parsing the API response. 'candidates' or 'text' key missing: {e}")
        st.subheader("Raw API Response (for debugging):")
        st.json(response_data) 
        return None
    except Exception as e:
        st.error(f"An unexpected error occurred in get_gemini_response ({type(e)}): {e}")
        return None

# --- Streamlit App ---

st.title("📅 CalPal")

if "credentials" not in st.session_state:
    st.session_state.credentials = None
if "auth_flow" not in st.session_state:
    st.session_state.auth_flow = None
if "gemini_api_key" not in st.session_state:
    st.session_state.gemini_api_key = load_api_key()

api_key_input = st.text_input(
    "Enter your Gemini API Key (it will be saved locally):", 
    value=st.session_state.gemini_api_key, 
    type="password"
)
if api_key_input and api_key_input != st.session_state.gemini_api_key:
    save_api_key(api_key_input)
    st.success("API Key saved!")

st.markdown("---")

if st.session_state.credentials is None:
    st.session_state.credentials = authenticate()

if st.session_state.credentials and st.session_state.credentials.valid:
    st.success("You are successfully logged in to Google Calendar!")
    
    if not st.session_state.gemini_api_key:
        st.warning("Please enter your Gemini API Key above to use the AI agent.")
    else:
        st.header("Tell me what to do:")
        command = st.text_input("e.g., 'Cancel my 3pm meeting tomorrow' or 'Schedule a meeting with Arnav'")
        
        if st.button("Process ➔"):
            if command:
                with st.spinner("CalPal is thinking..."):
                    json_response = get_gemini_response(st.session_state.gemini_api_key, command)
                    
                    if json_response:
                        clean_json = json_response.strip().strip("```json").strip("```").strip()
                        
                        try:
                            # --- FIX for AttributeError ---
                            # data can be a list or a dict.
                            intent_data = json.loads(clean_json)
                            
                            # Check if Gemini returned a list of requests (which we block)
                            if isinstance(intent_data, list):
                                st.warning("I can only schedule one meeting at a time. Please make separate requests.")
                                intent = "clarify"
                                data = {} # Set data to empty dict to avoid errors
                            else:
                                data = intent_data
                                intent = data.get("intent")
                            
                            # --- End of FIX ---

                            if intent == "check_events":
                                show_calendar_events(
                                    st.session_state.credentials, 
                                    data.get("start_date"), 
                                    data.get("end_date")
                                )
                                
                            elif intent == "schedule_event":
                                schedule_calendar_event(
                                    st.session_state.credentials, 
                                    data
                                )
                                
                            elif intent == "delete_event":
                                delete_calendar_event(
                                    st.session_state.credentials, 
                                    data
                                )
                            
                            elif intent == "find_and_delete_event":
                                find_and_delete_event(
                                    st.session_state.credentials,
                                    data
                                )
                            
                            elif intent == "clear_day":
                                clear_day_of_events(
                                    st.session_state.credentials,
                                    data
                                )
                                
                            elif intent == "clarify":
                                # Check if a message was provided, otherwise use a default
                                message = data.get("message", "I'm sorry, I don't understand. Can you rephrase?")
                                st.warning(message)
                                
                            else:
                                st.error("I understood the command, but I don't know how to handle that intent.")
                                
                        except json.JSONDecodeError as e:
                            st.error(f"Error parsing Gemini's JSON response: {e}")
                            st.error("Gemini returned invalid JSON, even after cleaning. Please try rephrasing your command.")
            else:
                st.error("Please enter a command.")

    st.markdown("---")
    if st.button("Log Out"):
        st.session_state.credentials = None
        st.session_state.auth_flow = None
        if os.path.exists(TOKEN_FILE):
            os.remove(TOKEN_FILE)
        st.rerun()

elif st.session_state.auth_flow:
    auth_code = st.text_input("2. Paste the authorization code here:")
    
    if st.button("Submit ➔"):
        if auth_code:
            try:
                flow = st.session_state.auth_flow
                flow.fetch_token(code=auth_code)
                creds = flow.credentials
                
                with open(TOKEN_FILE, "w") as token:
                    token.write(creds.to_json())
                
                st.session_state.credentials = creds
                st.session_state.auth_flow = None
                st.success("Authentication successful!")
                st.rerun()
            except Exception as e:
                st.error(f"Error fetching token: {e}. Please try rephrasing your command.")
                st.session_state.auth_flow = None
        else:
            st.error("Please paste the code first.")
else:
    if st.button("Log In"):
        st.session_state.credentials = authenticate()
        if st.session_state.credentials:
            st.rerun()
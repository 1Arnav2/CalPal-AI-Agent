📅 CalPal - The Calendar AI Agent

This is a simple but powerful AI agent built with Python and Streamlit. It allows you to manage your Google Calendar using natural language.

You can ask it to:

"Show my schedule for tomorrow"

"Schedule a meeting with Arnav for next Friday at 3 PM about our project"

"Add a weekly team sync every Monday at 10 AM for 4 weeks"

"Cancel my meeting with Karan tomorrow"

"Clear all my meetings for tomorrow"

🚀 How It Works

Streamlit Front-End: A simple web interface to type commands.

Gemini "Brain": The Gemini API parses the natural language command into a structured JSON "plan."

Python "Tools": A set of Python functions that read the JSON plan and execute it using the Google Calendar API (e.g., schedule_calendar_event, find_and_delete_event, clear_day_of_events).

🛠️ How to Set It Up

Clone the Repository:

git clone [https://github.com/YOUR_USERNAME/YOUR_REPO_NAME.git](https://github.com/YOUR_USERNAME/YOUR_REPO_NAME.git)
cd YOUR_REPO_NAME


Set up the Environment:

# Create a virtual environment (using Python 3.11)
python -m venv .venv
# Activate it
.venv\Scripts\activate.bat
# Install the required libraries
pip install -r requirements.txt


Get Your Credentials (CRITICAL):
This project requires two sets of secret keys. These files are listed in the .gitignore and will not be uploaded to GitHub. You must get your own.

credentials1.json (Google Calendar API):

Go to the Google Cloud Console.

Create a new project.

Enable the "Google Calendar API."

Go to "Credentials" -> "Create Credentials" -> "OAuth client ID."

Select "Desktop app" as the application type.

Download the JSON file and rename it to credentials1.json in your project folder.

gemini_api.key (Gemini API):

Go to Google AI Studio.

Create a new API key.

The app will ask you to paste this key in the UI on the first run, and it will save it as gemini_api.key.

Run the App:

streamlit run app.py

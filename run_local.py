import os
from dotenv import load_dotenv

load_dotenv()
os.environ["RATELIMIT_STORAGE_URI"] = "memory://"

from app import create_app

app = create_app()
app.config["SESSION_COOKIE_SECURE"] = False

if __name__ == "__main__":
    app.run(debug=True, port=8000)
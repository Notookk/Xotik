# Import environment variable handling from the OS module
from os import environ

# Import the function to load variables
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

try:
    # Try to get the 'handler' variable from environment
    handler = environ["handler"]

    # If 'handler' is an empty string, default it to "/"
    if handler == "":
        handler = "/"
except KeyError:
    # If 'handler' is not defined, default to "/" (bot command style)
    handler = "/"

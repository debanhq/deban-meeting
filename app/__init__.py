import os
import pathlib

# huggingface_hub reads this once, when first imported, so it is set as soon as
# any part of Deban is loaded.
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

APP_NAME = "Deban"  # what the program calls itself in its interfaces and files: not shown, not to be changed
# The name people see. One place: the Mac build stamps it into the app, the page
# is built with it, and putting "Deban" here puts the old name back.
SHOWN_NAME = (pathlib.Path(__file__).with_name("appname.txt")).read_text(encoding="utf-8").strip()
APP_VERSION = "1.0.7"

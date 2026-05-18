import importlib.util
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent
CHATBOT_APP = ROOT_DIR / "chatbot" / "app.py"

sys.path.insert(0, str(ROOT_DIR))

spec = importlib.util.spec_from_file_location("hifive_current_chatbot", CHATBOT_APP)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

if __name__ == "__main__":
    module.app.run(host="127.0.0.1", port=8000, debug=False, use_reloader=False)

import os, tempfile
from cryptography.fernet import Fernet
os.environ.update(DATA_DIR=tempfile.mkdtemp(), ENCRYPTION_KEY=Fernet.generate_key().decode(),
    META_APP_ID="1", SHOW_SOURCE="1", META_APP_SECRET="s", META_REDIRECT_URI="https://x/cb",
    META_CONFIGURATION_ID_INSTAGRAM="1821014925621267", META_CONFIGURATION_ID_FACEBOOK="555")

# Temporary preview tree only. Never point this process at any production resources.
import os, tempfile, secrets
for k in list(os.environ):
    if k not in {'PATH','LANG','LC_ALL','PORT','HOME','PYTHONPATH','PYTHONUNBUFFERED','PYTHONDONTWRITEBYTECODE','TZ'}:
        os.environ.pop(k)
scratch=tempfile.TemporaryDirectory()
os.environ.update(CEDAR_SQLITE=scratch.name+'/private.db',OWNER_EMAIL='preview@example.test',
                  CEDAR_OWNER_PASSWORD=secrets.token_urlsafe(32),APP_SECRET=secrets.token_urlsafe(48))


import os
from django.core.wsgi import get_wsgi_application

# Fail closed in production WSGI servers unless explicitly overridden.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.production_settings')
application = get_wsgi_application()

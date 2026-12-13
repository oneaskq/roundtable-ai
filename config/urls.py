from django.conf import settings
from django.urls import include, path
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import TemplateView
from operations.version import APP_VERSION
from workspace.reply_style import COMMAND_PATTERN

urlpatterns = [
    path('health/', lambda request: JsonResponse({'application': 'roundtable-internal', 'version': APP_VERSION})),
    path('', ensure_csrf_cookie(TemplateView.as_view(template_name='app.html', extra_context={
        'reply_style_pattern': COMMAND_PATTERN,
        'local_preview': lambda: settings.ENVIRONMENT == 'development',
        'open_trial': lambda: (settings.ENVIRONMENT == 'production' and settings.REGISTRATION_MODE == 'open'
                               and settings.UNLIMITED_HOURLY),
    })), name='home'),
    path('api/auth/', include('accounts.urls')),
    path('api/', include('workspace.urls')),
    path('api/', include('delivery.urls')),
]

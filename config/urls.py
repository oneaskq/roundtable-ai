from django.conf import settings
from django.urls import include, path
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import RedirectView, TemplateView
from config import mobile
from operations.version import APP_VERSION
from .mobile_download import assetlinks, download
from workspace.reply_style import COMMAND_PATTERN
from workspace.memory_rules import NO_HISTORY_PATTERN, NO_MEMORY_PATTERN, QUOTED_PATTERN
from delivery.public_research import NO_SEARCH_PATTERN

urlpatterns = [
    path('manifest.webmanifest', mobile.manifest, name='mobile_manifest'),
    path('sw.js', mobile.service_worker, name='mobile_worker'),
    path('health/', lambda request: JsonResponse({'application': 'roundtable-internal', 'version': APP_VERSION})),
    path('', TemplateView.as_view(template_name='about.html'), name='about'),
    path('about/', RedirectView.as_view(pattern_name='about', query_string=True)),
    path('download/', download, name='download'),
    path('.well-known/assetlinks.json', assetlinks),
    path('app/', ensure_csrf_cookie(TemplateView.as_view(template_name='app.html', extra_context={
        'reply_style_pattern': COMMAND_PATTERN,
        'no_search_pattern': NO_SEARCH_PATTERN,
        'no_memory_pattern': NO_MEMORY_PATTERN,
        'no_history_pattern': NO_HISTORY_PATTERN,
        'quote_pattern': QUOTED_PATTERN,
        'local_preview': lambda: settings.ENVIRONMENT == 'development',
        'open_trial': lambda: (settings.ENVIRONMENT == 'production' and settings.REGISTRATION_MODE == 'open'
                               and settings.UNLIMITED_HOURLY),
    })), name='home'),
    path('api/auth/', include('accounts.urls')),
    path('api/', include('workspace.urls')),
    path('api/', include('delivery.urls')),
]

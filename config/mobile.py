"""Public, user-independent resources for installing Roundtable on the home screen."""
from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_safe


@require_safe
def manifest(request):
    home = reverse('home')
    # The opaque artwork also fits entirely inside Android's maskable safe zone.
    icons = [
        {
            'src': static(f'icons/roundtable-{size}.png'),
            'sizes': f'{size}x{size}',
            'type': 'image/png',
            'purpose': purpose,
        }
        for size, purpose in ((192, 'any'), (512, 'any'), (512, 'maskable'))
    ]
    return JsonResponse({
        'id': home,
        'start_url': home,
        'scope': home,
        'name': '圆桌 AI',
        'short_name': '圆桌',
        'lang': 'zh-CN',
        'description': '向多个 AI 提问，对照依据、追问分歧，形成自己的判断。',
        'display': 'standalone',
        'theme_color': '#ffffff',
        'background_color': '#ffffff',
        'icons': icons,
    }, content_type='application/manifest+json', json_dumps_params={'ensure_ascii': False},
        headers={'Cache-Control': 'no-cache'})


@require_safe
def service_worker(request):
    # Serve at the root so the worker can control launches of "/" on any host.
    script = settings.BASE_DIR / 'static' / 'mobile' / 'sw.js'
    return FileResponse(script.open('rb'), content_type='text/javascript; charset=utf-8',
                        headers={'Cache-Control': 'no-cache'})

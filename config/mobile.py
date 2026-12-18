"""Public, user-independent resources for installing Roundtable on the home screen."""
from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_safe


@require_safe
def manifest(request):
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
        # Keep the original install identity and scope when moving the workspace.
        'id': '/',
        'start_url': reverse('home'),
        'scope': '/',
        'name': '圆桌 AI',
        'short_name': '圆桌',
        'lang': 'zh-CN',
        'description': '用圆桌写报告、整理数据、写代码。提交前，请多个 AI 交叉检查，找出错漏。',
        'display': 'standalone',
        'theme_color': '#ffffff',
        'background_color': '#ffffff',
        'icons': icons,
    }, content_type='application/manifest+json', json_dumps_params={'ensure_ascii': False},
        headers={'Cache-Control': 'no-cache'})


@require_safe
def service_worker(request):
    # The root scope covers both the original and current launch URLs.
    script = settings.BASE_DIR / 'static' / 'mobile' / 'sw.js'
    return FileResponse(script.open('rb'), content_type='text/javascript; charset=utf-8',
                        headers={'Cache-Control': 'no-cache'})

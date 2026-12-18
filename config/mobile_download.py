from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe


def is_official(request):
    # Self-hosted instances must not associate their origin with the official app.
    return request.is_secure() and request.get_host().lower() in {'yuanzhuo-ai.com', 'yuanzhuo-ai.com:443'}


@require_safe
def download(request):
    return render(request, 'download.html', {'official': is_official(request)})


@require_safe
def assetlinks(request):
    if not is_official(request):
        raise Http404
    return JsonResponse([{
        'relation': ['delegate_permission/common.handle_all_urls'],
        'target': {
            'namespace': 'android_app',
            'package_name': 'com.yuanzhuo_ai.roundtable',
            'sha256_cert_fingerprints': [
                '07:33:36:FE:9E:14:BB:33:FE:48:FF:C2:89:86:1E:53:C1:F7:CB:FE:B2:6A:FD:A9:E3:78:A8:69:93:E6:07:8B',
            ],
        },
    }], safe=False)

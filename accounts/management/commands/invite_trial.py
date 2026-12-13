from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.trial_invitations import issue, revoke


class Command(BaseCommand):
    help = '生成绑定邮箱的一次性邀请码，重发使旧码失效。仅向当前终端输出一次，不发邮件。'

    def add_arguments(self, parser):
        parser.add_argument('email')
        action = parser.add_mutually_exclusive_group()
        action.add_argument('--hours', type=int, default=48, help='有效小时数，默认 48，最多 168')
        action.add_argument('--revoke', action='store_true', help='撤销尚未使用的邀请，不影响已有账号')

    def handle(self, *args, **options):
        try:
            if options['revoke']:
                if not revoke(options['email']):
                    raise CommandError('没有找到可撤销的邀请。')
                self.stdout.write('已撤销邀请。')
            else:
                self.stdout.write(issue(options['email'], options['hours']))
        except ValidationError as exc:
            raise CommandError(' '.join(exc.messages)) from None

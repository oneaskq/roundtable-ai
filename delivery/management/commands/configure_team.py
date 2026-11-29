"""Select existing local connections per role without contacting a model provider."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from delivery.catalog import chat_available
from delivery.connections import ConnectionError, get_connection, load_named_connection
from delivery.team_config import ROLES, SOURCES, load_routes, resolve_team, save_routes, team_summary


class Command(BaseCommand):
    help = '查看或设置文字团队各角色的已有连接；不读取用户对话、不发起模型调用。'

    def add_arguments(self, parser):
        parser.add_argument('--interactive', action='store_true', help='从已验收的不同连接中选择两至三位成员')
        for role, label in ROLES:
            parser.add_argument('--' + role, choices=SOURCES, help=f'{label}使用的已保存连接')

    def choose_members(self):
        choices = []
        seen = set()
        # Prefer stable named routes if the active connection is a duplicate.
        for source in sorted(SOURCES, key=lambda name: name == 'current'):
            connection = get_connection() if source == 'current' else load_named_connection(source)
            if connection and connection.configured and connection.fingerprint not in seen and chat_available(connection):
                choices.append(source)
                seen.add(connection.fingerprint)
                self.stdout.write(f'{len(choices)}. {connection.provider_label} · {connection.model}')
        if len(choices) < 2:
            raise CommandError(f'当前已就绪 {len(choices)} 位，还差 {2 - len(choices)} 位。请先配置并分别验收模型，再回来组建圆桌。')
        selected = input('输入两至三位成员的序号，以空格分隔后回车保存（如 1 2）；直接回车取消：').strip()
        if not selected:
            return None
        indexes = selected.split()
        allowed = {str(i + 1): source for i, source in enumerate(choices)}
        if not 2 <= len(indexes) <= 3 or len(set(indexes)) != len(indexes) or any(i not in allowed for i in indexes):
            raise CommandError('请选择两至三个不同的有效序号。原配置已保留。')
        members = [allowed[i] for i in indexes]
        return dict(proposer=members[0], challenger=members[1], reviewer=members[-1],
                    synthesizer=members[0], verifier=members[1])

    def handle(self, *args, **options):
        try:
            changes = {role: options[role] for role, _ in ROLES if options[role] is not None}
            interactive = options['interactive']
            if (changes or interactive) and getattr(settings, 'TEAM_ROLE_CONNECTIONS', None) is not None:
                raise ConnectionError('团队角色由应用设置指定，请先调整应用设置后再使用本机配置。')
            if interactive:
                if changes:
                    raise CommandError('组队向导和单独的角色选项应分开使用。')
                changes = self.choose_members()
                if not changes:
                    self.stdout.write('已取消，原团队配置保留。')
                    return
                routes = changes
            else:
                routes = load_routes()
                routes.update(changes)
            connections = resolve_team(routes)
            if changes:
                if not all(connection.configured for connection in connections.values()):
                    raise ConnectionError('所选连接尚未配置完整，团队设置未保存。')
                if interactive and not team_summary(connections)['decision_ready']:
                    raise ConnectionError('成员状态已改变，请重新选择已就绪的模型。')
                save_routes(routes)
                self.stdout.write(self.style.SUCCESS('团队配置已保存；下次调用须按新的团队配置重新确认。'))
            for role, label in ROLES:
                connection = connections[role]
                self.stdout.write(f'{label}（{role}）：{routes[role]} / {connection.provider or "未配置"} / {connection.model or "未配置"}')
            self.stdout.write('此操作没有发起模型调用，也没有自动启用能力。各连接须分别完成真实验收。')
            self.stdout.write('当前角色路由是初始配置，尚未完成各角色模型优选。')
        except ConnectionError as error:
            raise CommandError(str(error)) from None
        except (EOFError, KeyboardInterrupt):
            self.stdout.write('已取消。')

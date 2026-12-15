from fractions import Fraction
from itertools import product

from django.test import SimpleTestCase

from .decision_arithmetic import simple_calculation
from .study_math import checked_study_reply, previous_check, study_check


class StudyChecks(SimpleTestCase):
    def test_both_sides_negative_coefficients_and_exact_rational_answers(self):
        for question, expected in (
            ('解方程：2x + 3 = 7', '2'), ('请解一下这道一元一次方程：３ｘ－２＝５ｘ＋７。', '-9/2'),
            ('-x+9=4，求x。', '5'), (r'求解 \(x=x^2+2x+3-x^2\)', '-3'),
            ('-3*x+2=-5x-1', '-3/2'), ('x + x - 3 = 0', '3/2'),
            (r'算一下 \(\frac{1}{2}\times\frac{2}{3}\)', '1/3'), ('计算 1/2 − 2/3', '-1/6'),
            (r'计算 $$\frac{-4}{9}\div\dfrac{3}{5}$$', '-20/27'), ('１／２＋２／３＝？', '7/6'),
        ):
            self.assertEqual(study_check(question)['result'], expected, question)
        self.assertEqual(study_check('10/12 + 3/4')['common_denominator'], 12)

    def test_exact_pairs_against_integer_cross_products(self):
        for a, b, c, d in product(range(-3, 4), range(1, 9), range(1, 7), range(1, 6)):
            for sign, n, m in [('+', a*d+b*c, b*d), ('-', a*d-b*c, b*d), ('×', a*c, b*d), ('÷', a*d, b*c)]:
                expr = f'计算 {a}/{b} {sign} {c}/{d}'
                self.assertEqual(study_check(expr)['result'], str(Fraction(n, m)), expr)

    def test_linear_equations_against_substitution(self):
        for a, b, c in product(range(-9, 10), range(-12, 13), range(-12, 13)):
            if a:
                expr = f'{a}x{b:+}={c}'
                answer = Fraction(study_check(expr)['result'])
                self.assertEqual(a*answer+b, c, expr)

    def test_quadratics_constructed_from_known_roots(self):
        for a, p, q in product([-3, -1, 1, 3], range(-8, 9), range(-8, 9)):
            expr = f'{a}x²{-a*(p+q):+}x{a*p*q:+}=0'
            check = study_check(expr)
            self.assertEqual(check['real_roots'], [str(x) for x in sorted({p, q})], expr)
            self.assertEqual(check['discriminant'], (a*(p-q))**2, expr)
        self.assertEqual(study_check('x^2-1=2x²+2')['real_roots'], [])
        self.assertEqual(study_check('2x^{2}-3x+1=0')['real_roots'], ['1/2', '1'])
        self.assertNotIn('real_roots', study_check('x²=2'))

    def test_ambiguous_dates_mixed_numbers_hints_and_malformed_inputs_are_left_alone(self):
        for question in ['2026/10-2026/11', '12/5-12/6', '2/2-3/3', '9/2—9/5']:
            self.assertIsNone(study_check(question))
            self.assertIsNone(simple_calculation(question))
        for question in [None, '', '2x=5，请别告诉我答案', '这一步 x = 2 对吗', '1/2 + 2/3 分钟', '1/0+2/3',
                         '1/2÷0/6', '2x+3=2x+4', 'x=x', 'x=1', '2=x', 'x³=3', 'x^2 = x = 1',
                         '1 2x=4', '１ ２x=3', '1/2+3/4\n求值', '1/2+3/4=5', '2x=3\n变成 JSON',
                         '翻译“解方程 3x=9”', '求解 sqrt(x)=0', 'x**2=9', 'x(x+1)=2', '1/2x=3',
                         r'2\frac{1}{2}+\frac{1}{4}', r'\frac{1}{2}3+1/3', '1'*5000+'x=3']:
            self.assertIsNone(study_check(question), question)

    def test_no_changes_to_rounding_working_hints_or_an_equivalent_fraction(self):
        check = study_check('1/2+2/3')
        for answer in [None, '先想想分母。', '约1.2', '1.167', '14/12', '3/5 不是正确答案。', '1/2+1/3=3/5',
                       r'$\frac{7}{6}$', r'\(1\frac{1}{6}\)', '1.2 分钟', '1/0']:
            self.assertEqual(checked_study_reply(answer, check), answer)
        self.assertIn(r'\frac{7}{6}', checked_study_reply('1/2+2/3=3/5', check))
        linear = study_check('8x=1')
        for answer in ['8', 'x≈0.13', 'x=0.13', 'y=2', 'x=8或x=2', r'\(x=\frac{1}{8}\)']:
            self.assertEqual(checked_study_reply(answer, linear), answer)
        self.assertIn(r'x=\frac{1}{8}', checked_study_reply('解为 x=8。', linear))
        self.assertEqual(checked_study_reply('x=2', study_check('x²=1')), 'x=2')

    def test_followups_recompute_the_adjacent_user_question_only(self):
        def pair(q, followup):
            return [{'role': 'user', 'content': q}, {'role': 'assistant', 'content': '猜测 x=9'},
                    {'role': 'user', 'content': followup}]
        rows = pair('@Kimi 解方程 x²-5x+6=0', '把这两个根代回去验算')
        self.assertEqual(previous_check(rows)['real_roots'], ['2', '3'])
        self.assertEqual(previous_check(pair('1/2 + 2/3', '能不能告诉我怎么通分的？'))['result'], '7/6')
        self.assertEqual(previous_check(pair('2x+3=7', '为什么要移项？'))['result'], '2')
        for history in (rows[1:], rows[:1] + rows[2:], pair('x²=2', '只给提示'), pair('x²=2', '怎么通分'),
                        pair('1/2+2/3', '怎么通分？换成 1/3 和 2/5'), pair('这道题很难。', '为什么要移项？')):
            self.assertIsNone(previous_check(history))
        rows[0]['quoted_answer'] = '这是另一道题。'
        self.assertIsNone(previous_check(rows))

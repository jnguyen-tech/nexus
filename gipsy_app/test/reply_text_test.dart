import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:gipsy/reply_text.dart';

void main() {
  test('bold, links and code become styled pieces', () {
    final s = parseInline('I\'d look at **Bristol-Myers Squibb (BMY)**, see [sec.gov](https://www.sec.gov) or `AMKR`.');
    expect(s.map((e) => e.text).join(), "I'd look at Bristol-Myers Squibb (BMY), see sec.gov or AMKR.");
    expect(s.firstWhere((e) => e.bold).text, 'Bristol-Myers Squibb (BMY)');
    expect(s.firstWhere((e) => e.link != null).link, 'https://www.sec.gov');
    expect(s.firstWhere((e) => e.code).text, 'AMKR');
  });

  test('italic and bare links, but not maths or snake_case', () {
    final s = parseInline('An *easy* read at https://tradingview.com. 2 * 3 * 4 and my_file_name stay.');
    expect(s.firstWhere((e) => e.italic).text, 'easy');
    expect(s.firstWhere((e) => e.link != null).link, 'https://tradingview.com');
    expect(s.map((e) => e.text).join(), contains('2 * 3 * 4 and my_file_name stay.'));
  });

  test('bold with a link inside', () {
    final s = parseInline('**SEC Filings**: Visit [https://www.sec.gov](https://www.sec.gov) now');
    expect(s.first.text, 'SEC Filings');
    expect(s.first.bold, isTrue);
    expect(s.where((e) => e.link != null).single.text, 'https://www.sec.gov');
  });

  test('lines: headings, bullets, numbers', () {
    final l = parseLines('## Picks\n- one\n2. two\nplain');
    expect(l[0].heading, 2);
    expect(l[0].text, 'Picks');
    expect(l[1].bullet, '•');
    expect(l[2].bullet, '2.');
    expect(l[3].bullet, isNull);
  });

  testWidgets('shows no stars on screen', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: ReplyText('Pick **BMY** or [ORCL](https://x.com)'))));
    final st = tester.widget<SelectableText>(find.byType(SelectableText));
    expect(st.textSpan!.toPlainText(), 'Pick BMY or ORCL');
  });
}

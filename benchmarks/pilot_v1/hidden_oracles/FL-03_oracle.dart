import 'package:flutter_test/flutter_test.dart';
import 'package:app/finance/summary.dart';

void main() {
  test('hidden vnd formatting and category summary', () {
    expect(formatVnd(1250000), '1.250.000 đ');
    expect(formatVnd(-50000), '-50.000 đ');
    final s = summarizeByCategory([Expense('food', 40000), Expense('food', 60000), Expense('bus', 15000)]);
    expect(s['food'], 100000);
    expect(s['bus'], 15000);
  });
}

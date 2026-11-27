import 'package:flutter_test/flutter_test.dart';
import 'package:app/timer/pomodoro.dart';

void main() {
  test('hidden pomodoro 4-round long break', () {
    final p = PomodoroController(focusSeconds: 10, shortBreakSeconds: 5, longBreakSeconds: 15);
    p.start();
    for (int i = 0; i < 3; i++) {
      p.tick(10);
      expect(p.phase, Phase.shortBreak);
      p.tick(5);
      expect(p.phase, Phase.focus);
    }
    p.tick(10);
    expect(p.phase, Phase.longBreak);
  });
}

import 'package:flutter_test/flutter_test.dart';
import 'package:game2048/engine/board.dart';

void main() {
  test('hidden single merge per tile per move', () {
    final b = Game2048Board([
      [2, 2, 2, 2],
      [0, 0, 0, 0],
      [0, 0, 0, 0],
      [0, 0, 0, 0],
    ]);
    b.slideLeft();
    expect(b.grid[0], [4, 4, 0, 0]);
    expect(b.score, 8);
  });
}

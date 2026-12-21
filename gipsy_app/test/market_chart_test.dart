import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:gipsy/market_chart.dart';

Map<String, dynamic> priceChart() {
  const n = 60;
  final c = [for (var i = 0; i < n; i++) 100.0 + i];
  return {
    'kind': 'price',
    'symbol': 'GC=F',
    'name': 'Gold',
    'range': '3mo',
    'interval': '1d',
    'style': 'candles',
    'yield': false,
    't': [for (var i = 0; i < n; i++) 1700000000 + i * 86400],
    'o': [for (final v in c) v - 0.5],
    'h': [for (final v in c) v + 1],
    'l': [for (final v in c) v - 1],
    'c': c,
    'v': [for (var i = 0; i < n; i++) 1000 + i],
    'lines': [
      {
        'label': 'EMA20',
        'color': '#FA992C',
        'values': [for (var i = 0; i < n; i++) i < 5 ? null : 99.0 + i],
      },
    ],
    'stats': {'last': '159.00', 'change': '+59.00%', 'rsi14': 71.2},
    'tradingview': 'https://www.tradingview.com/chart/?symbol=COMEX%3AGC1%21&interval=D',
  };
}

void main() {
  testWidgets('price chart shows name, EMA legend and TradingView button', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: MarketChart(data: priceChart())),
      ),
    );
    expect(find.text('Gold'), findsOneWidget);
    expect(find.textContaining('EMA20'), findsOneWidget);
    expect(find.textContaining('RSI'), findsOneWidget);
    expect(find.text('Open in TradingView'), findsOneWidget);
  });

  testWidgets('comparison chart uses friendly names', (tester) async {
    final data = {
      'kind': 'compare',
      'range': '1y',
      'interval': '1d',
      't': [1, 2, 3],
      'series': [
        {
          'label': 'GC=F',
          'name': 'Gold',
          'color': '#FA992C',
          'values': [0, 1.5, 3],
          'tradingview': 'https://x',
        },
        {
          'label': 'DX-Y.NYB',
          'name': 'US Dollar Index',
          'color': '#4FC3F7',
          'values': [0, -1, -2],
        },
      ],
      'correlation': {'GC=F vs DX-Y.NYB': -0.4},
    };
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: MarketChart(data: data)),
      ),
    );
    expect(find.textContaining('Gold  vs  US Dollar Index'), findsOneWidget);
    expect(find.textContaining('Correlation'), findsOneWidget);
  });

  testWidgets('too little data draws nothing', (tester) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: MarketChart(
            data: {
              'kind': 'price',
              't': [1],
            },
          ),
        ),
      ),
    );
    expect(find.byType(CustomPaint), findsWidgets); // Scaffold's own; no crash
  });
}

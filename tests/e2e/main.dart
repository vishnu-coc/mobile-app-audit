// Demo app for the end-to-end test. It has a slow list, a leak and needless rebuilds on purpose.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';

const api = 'http://10.0.2.2:8090/api'; // the network lab, which forwards to the demo backend

Future<dynamic> call(String method, String path, {Object? body, String? token}) async {
  final client = HttpClient();
  try {
    final r = await client.openUrl(method, Uri.parse('$api$path'));
    r.headers.contentType = ContentType.json;
    if (token != null) r.headers.set('Authorization', 'Bearer $token');
    if (body != null) r.write(jsonEncode(body));
    final res = await r.close();
    return jsonDecode(await res.transform(utf8.decoder).join());
  } finally {
    client.close();
  }
}

void main() => runApp(const MaterialApp(debugShowCheckedModeBanner: false, home: LoginScreen()));

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final email = TextEditingController(), password = TextEditingController();
  String error = '';

  Future<void> login() async {
    if (email.text.isEmpty || password.text.isEmpty) return setState(() => error = 'Enter e-mail and password');
    try {
      final r = await call('POST', '/auth/login2', body: {'email': email.text, 'password': password.text});
      final items = await call('GET', '/items', token: r['data']['accessToken']);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(MaterialPageRoute(builder: (_) => ItemsScreen(items: items as List)));
    } catch (e) {
      setState(() => error = 'Could not sign in');
    }
  }

  @override
  void dispose() {
    email.dispose();
    password.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Sign in')),
        body: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(children: [
            Semantics(identifier: 'email_field', child: TextField(controller: email, decoration: const InputDecoration(labelText: 'E-mail'))),
            Semantics(identifier: 'password_field', child: TextField(controller: password, obscureText: true, decoration: const InputDecoration(labelText: 'Password'))),
            const SizedBox(height: 16),
            Semantics(identifier: 'login_button', child: ElevatedButton(onPressed: login, child: const Text('Continue'))),
            Text(error),
          ]),
        ),
      );
}

class ItemsScreen extends StatefulWidget {
  const ItemsScreen({super.key, required this.items});
  final List items;
  @override
  State<ItemsScreen> createState() => _ItemsScreenState();
}

class _ItemsScreenState extends State<ItemsScreen> {
  int offset = 0;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Items'), actions: [
          Semantics(
              identifier: 'help_button',
              child: IconButton(icon: const Icon(Icons.help), tooltip: 'Help', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const HelpScreen())))),
        ]),
        body: NotificationListener<ScrollUpdateNotification>(
          onNotification: (n) {
            setState(() => offset = n.metrics.pixels.toInt()); // planted: rebuilds the whole screen on every scroll step
            return false;
          },
          child: ListView.builder(itemCount: widget.items.length, itemBuilder: (_, i) => ItemTile(title: widget.items[i]['title'] as String)),
        ),
      );
}

class ItemTile extends StatelessWidget {
  // ignore: prefer_const_constructors_in_immutables
  ItemTile({super.key, required this.title});
  final String title;
  @override
  Widget build(BuildContext context) => ListTile(
        title: Text(title),
        leading: const Icon(Icons.star),
        onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => DetailScreen(title: title))),
      );
}

class HelpScreen extends StatefulWidget {
  const HelpScreen({super.key});
  @override
  State<HelpScreen> createState() => _HelpScreenState();
}

class _HelpScreenState extends State<HelpScreen> {
  late final Timer timer = Timer.periodic(const Duration(seconds: 1), (_) {});

  @override
  void initState() {
    super.initState();
    timer.isActive;
  }

  @override
  void dispose() {
    timer.cancel(); // the healthy counterpart of DetailScreen
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(appBar: AppBar(title: const Text('Help')), body: const Center(child: Text('Help page')));
}

class DetailScreen extends StatefulWidget {
  const DetailScreen({super.key, required this.title});
  final String title;
  @override
  State<DetailScreen> createState() => _DetailScreenState();
}

class _DetailScreenState extends State<DetailScreen> {
  int seconds = 0;

  @override
  void initState() {
    super.initState();
    Timer.periodic(const Duration(seconds: 1), (_) => seconds++); // planted: never cancelled, so the screen leaks
  }

  @override
  Widget build(BuildContext context) => Scaffold(appBar: AppBar(title: Text('Detail ${widget.title}')), body: const Center(child: Text('Detail page')));
}

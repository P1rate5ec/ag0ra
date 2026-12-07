import 'package:material_ui/material_ui.dart';

/// About page with open-source notices.
class AboutAgoraScreen extends StatelessWidget {
  const AboutAgoraScreen({super.key});

  // The Apache 2.0 attribution must stay: it names the upstream work and its licence.
  static const zulipNotice =
    'The Chats tab and much of this app are built on the Zulip Flutter app '
    '(https://github.com/zulip/zulip-flutter), Copyright Kandra Labs, Inc. and '
    'contributors, licensed under the Apache License, Version 2.0. Agora has modified it: '
    'see UPSTREAM.md in the source for every change. You may obtain a copy of the License at '
    'http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed '
    'to in writing, software distributed under the License is distributed on an "AS IS" BASIS, '
    'WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND.';

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('About Agora')),
    body: ListView(padding: const EdgeInsets.all(16), children: [
      Text('Agora', style: Theme.of(context).textTheme.headlineMedium),
      const Text('Find people to think with.'),
      const SizedBox(height: 24),
      Text('Open-source notices', style: Theme.of(context).textTheme.titleMedium),
      const SizedBox(height: 8),
      const Text(zulipNotice),
      const SizedBox(height: 12),
      OutlinedButton(
        onPressed: () => showLicensePage(context: context, applicationName: 'Agora'),
        child: const Text('All open-source licenses')),
    ]));
}

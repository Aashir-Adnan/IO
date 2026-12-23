import 'core/voice_stream.dart';
import 'package:http/http.dart' as http;
import 'app.dart';
import 'core/chat_store.dart';
import 'core/db.dart';
import 'core/home_server.dart';
import 'core/web.dart';
import 'core/llm.dart';
import 'core/orchestrator.dart';
import 'core/phone_update.dart';
import 'core/secure_store.dart';
import 'features/chat/chat_controller.dart';
import 'features/tasks/tasks_controller.dart';
import 'features/update/update_state.dart';
import 'core/stop.dart';
import 'sync/auth.dart';
import 'sync/drive_store.dart';
import 'sync/sync_manager.dart';

/// The real object graph: on-device SQLite, the keystore, and the paired
/// desktop's local model for every model call (no cloud AI).
Future<AppServices> bootstrapServices() async {
  final db = await openIoDatabase();
  final secure = SecureStore();
  await secure.forgetLegacyApiKey();
  final home = HomeServerStore();
  final llm = HomeLlm(http: http.Client(), prompts: AssetPromptSource(), home: home.load);
  final auth = GoogleAuthProvider();
  final sync = SyncManager(
    db: db, auth: auth, configured: auth.configured,
    storeFactory: () => GoogleDriveStore(http.Client(), auth.accessToken),
  );
  final web = HomeWebClient(http.Client(), home.load);
  final chat = ChatController(ChatStore(db), Orchestrator(db, llm, web: web),
      onTurnDone: sync.poke, stopDesktop: HomeStop(http.Client(), home.load).call);
  final tasks = TasksController(db, onChanged: sync.poke);
  await chat.load();
  await sync.refresh();
  sync.start();
  return AppServices(
    secureStore: secure, chat: chat, tasks: tasks, sync: sync,
    home: home, homeCheck: web.check,
    update: UpdateState(
        source: DesktopUpdateSource(http.Client(), home.load),
        installer: ChannelInstaller(), kv: secure.kv),
    voice: DesktopVoiceBackend(home.load, MicAudioSource()),
    dispose: () async {
      sync.dispose();
      await db.close();
    },
  );
}

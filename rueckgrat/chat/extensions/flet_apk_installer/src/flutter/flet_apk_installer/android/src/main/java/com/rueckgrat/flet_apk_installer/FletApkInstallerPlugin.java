package com.rueckgrat.flet_apk_installer;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;

import androidx.annotation.NonNull;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/** #285 installs an update of this app from a downloaded apk for apk_installer.dart: one PackageInstaller session. */
public class FletApkInstallerPlugin implements FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler {
    static final String TAG = "flet_apk_installer";

    private MethodChannel channel;
    private Context context;
    private Activity activity;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());

    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding binding) {
        context = binding.getApplicationContext();
        channel = new MethodChannel(binding.getBinaryMessenger(), "rueckgrat/apk_installer");
        channel.setMethodCallHandler(this);
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding binding) {
        channel.setMethodCallHandler(null);
    }

    @Override
    public void onAttachedToActivity(@NonNull ActivityPluginBinding binding) {
        activity = binding.getActivity();
    }

    @Override
    public void onReattachedToActivityForConfigChanges(@NonNull ActivityPluginBinding binding) {
        activity = binding.getActivity();
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() {
        activity = null;
    }

    @Override
    public void onDetachedFromActivity() {
        activity = null;
    }

    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        switch (call.method) {
            case "canInstall":
                result.success(canInstall());
                break;
            case "openInstallSettings":
                result.success(openInstallSettings());
                break;
            case "install":
                String path = call.argument("path");
                // writing 160 MB into the session takes a while: off the main thread, the answer on it
                executor.execute(() -> {
                    boolean committed = install(path);
                    main.post(() -> result.success(committed));
                });
                break;
            default:
                result.notImplemented();
        }
    }

    private boolean canInstall() {
        return Build.VERSION.SDK_INT < 26 || context.getPackageManager().canRequestPackageInstalls();
    }

    private boolean openInstallSettings() {
        if (Build.VERSION.SDK_INT < 26) return false;
        Intent intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + context.getPackageName()));
        if (activity != null) {
            activity.startActivity(intent);
        } else {
            context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        }
        return true;
    }

    /** the apk into a new session and committed: InstallStatusReceiver gets the result, Android stops the app to update it */
    private boolean install(String path) {
        PackageInstaller installer = context.getPackageManager().getPackageInstaller();
        int id = -1;
        try {
            File apk = new File(path);
            PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(context.getPackageName());
            params.setSize(apk.length());
            if (Build.VERSION.SDK_INT >= 31) {
                // no confirmation when the app updates itself (Android 12+), Android asks anyway where it has to
                params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
            }
            if (Build.VERSION.SDK_INT >= 34) {
                params.setRequestUpdateOwnership(true);
            }
            id = installer.createSession(params);
            try (PackageInstaller.Session session = installer.openSession(id)) {
                try (InputStream in = new FileInputStream(apk); OutputStream out = session.openWrite("base.apk", 0, apk.length())) {
                    byte[] buffer = new byte[1 << 16];
                    int n;
                    while ((n = in.read(buffer)) >= 0) {
                        out.write(buffer, 0, n);
                    }
                    session.fsync(out);
                }
                Intent status = new Intent(context, InstallStatusReceiver.class).setPackage(context.getPackageName());
                // mutable: Android adds the status and the confirmation intent to it
                int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                session.commit(PendingIntent.getBroadcast(context, id, status, flags).getIntentSender());
            }
            return true;
        } catch (IOException | RuntimeException e) {
            Log.e(TAG, "could not install " + path, e);
            if (id != -1) {
                try {
                    installer.abandonSession(id);
                } catch (RuntimeException ignored) {
                }
            }
            return false;
        }
    }
}

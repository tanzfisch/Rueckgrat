package com.rueckgrat.flet_apk_installer;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

/** #285 Android stopped the app to update it and does not start it again: a notification that opens it. (Starting the
 *  foreground service alone would not help, the connection lives in the app, which Android does not let a broadcast open) */
public class PackageReplacedReceiver extends BroadcastReceiver {
    private static final String CHANNEL_ID = "rueckgrat_updates";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (!Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) return;
        if (Build.VERSION.SDK_INT >= 33
                && context.checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(new NotificationChannel(CHANNEL_ID, "Updates", NotificationManager.IMPORTANCE_DEFAULT));
            builder = new Notification.Builder(context, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(context);
        }
        // the white logo of flet_notifications (res/drawable-*), Android's download icon without it
        int icon = context.getResources().getIdentifier("ic_stat_rueckgrat", "drawable", context.getPackageName());
        builder.setSmallIcon(icon != 0 ? icon : android.R.drawable.stat_sys_download_done)
                .setContentTitle("Rückgrat was updated")
                .setContentText("Tap to open it again")
                .setAutoCancel(true);
        Intent launch = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
        if (launch != null) {
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
            builder.setContentIntent(PendingIntent.getActivity(context, 1, launch, flags));
        }
        manager.notify(285, builder.build());
    }
}

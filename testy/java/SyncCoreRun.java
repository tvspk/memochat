package io.github.tvspk.memochat;

import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;

/**
 * Runs one SyncCore.run() for testy/test_synccore.py (on a computer, against a fake GitHub).
 * args: api token code repo branch packFile uploadedHash|- nowMillis  → prints the Result as JSON
 */
public class SyncCoreRun {
    public static void main(String[] a) throws Exception {
        SyncCore.API = a[0];
        JSONObject pack = new JSONObject(new String(Files.readAllBytes(Paths.get(a[5])), StandardCharsets.UTF_8));
        SyncCore.Result r = new SyncCore(a[1], a[2], a[3], a[4]).run(pack, "-".equals(a[6]) ? null : a[6], null, Long.parseLong(a[7]));
        JSONObject o = new JSONObject().put("uploaded", r.uploaded).put("uploadedHash", r.uploadedHash == null ? JSONObject.NULL : r.uploadedHash)
            .put("remoteNews", r.remoteNews).put("alarms", r.alarms == null ? JSONObject.NULL : r.alarms)
            .put("error", r.error == null ? JSONObject.NULL : r.error);
        System.out.println(o.toString());
    }
}

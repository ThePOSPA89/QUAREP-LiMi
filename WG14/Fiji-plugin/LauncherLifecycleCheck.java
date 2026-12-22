import java.nio.file.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Test-only harness: cancellation, startup errors, and GUI config JSON escaping. */
public class LauncherLifecycleCheck {
    public static void main(String[] args) throws Exception {
        Path run = Paths.get(args[1]).toAbsolutePath();
        Files.createDirectories(run);
        if (args[0].equals("plots")) {
            for (Path plot : WG14_Temperature_Analysis.detailedPlots(run))
                System.out.println(run.relativize(plot).toString().replace(java.io.File.separatorChar, '/'));
        } else if (args[0].equals("cancel")) {
            AtomicBoolean flag = new AtomicBoolean(true);
            int code = WG14_Temperature_Analysis.execute(args[2], run, flag, false);
            if (code != 130) throw new AssertionError("Expected cancellation");
            if (!new String(Files.readAllBytes(run.resolve("launcher_status.txt")), "UTF-8").equals("cancelled\n")) throw new AssertionError("Missing cancellation status");
        } else if (args[0].equals("missing")) {
            try {
                WG14_Temperature_Analysis.execute(run.resolve("nonexistent-python").toString(), run, new AtomicBoolean(false), false);
                throw new AssertionError("Expected startup failure");
            } catch (java.io.IOException expected) {
                if (!Files.exists(run.resolve("run.log"))) throw new AssertionError("No startup log");
            }
        } else {
            String sample = "C:\\Users\\Müller\\a \"quoted\" file\n.csv";
            System.out.println(WG14_Temperature_Analysis.json(java.util.Arrays.asList(sample, true, 1.5, null)));
        }
    }
}

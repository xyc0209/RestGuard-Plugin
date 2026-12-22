package com.evaluate.score.linting;
import com.puppycrawl.tools.checkstyle.Checker;
import com.puppycrawl.tools.checkstyle.DefaultConfiguration;
import com.puppycrawl.tools.checkstyle.PropertiesExpander;
import com.puppycrawl.tools.checkstyle.api.*;
import com.puppycrawl.tools.checkstyle.ConfigurationLoader;
import org.xml.sax.InputSource;

import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;
import java.util.stream.Collectors;

/**
 * Run Checkstyle on in-memory Java code and return violations.
 * - Uses Google style from the checkstyle JAR (/google_checks.xml).
 * - Optionally respects a classpath suppressions.xml if present.
 */
public class CheckstyleRunner {

    /** Result DTO for one violation. */
    public static class Violation {
        public final String rule;
        public final String source;
        public final String message;
        public final SeverityLevel severity;
        public final int line;
        public final int column;
        public final String filePath;

        public Violation(String rule, String source, String message, SeverityLevel severity,
                         int line, int column, String filePath) {
            this.rule = rule;
            this.source = source;
            this.message = message;
            this.severity = severity;
            this.line = line;
            this.column = column;
            this.filePath = filePath;
        }

        @Override
        public String toString() {
            return String.format("%s [%s] %s (%s:%d:%d)", rule, severity, message, filePath, line, column);
        }
    }

    /** Summary for scoring (can be directly used in the Score Agent). */
    public static class LintSummary {
        public final List<Violation> violations;
        public final Map<SeverityLevel, Long> countsBySeverity;
        public final int total;

        public LintSummary(List<Violation> violations) {
            this.violations = violations;
            this.countsBySeverity = violations.stream()
                    .collect(Collectors.groupingBy(v -> v.severity, Collectors.counting()));
            this.total = violations.size();
        }

        /** Example: a simple "lower is better" scoring function (you can customize weights). */
        public double score(double base, double perInfoPenalty, double perWarnPenalty, double perErrPenalty) {
            long infos = countsBySeverity.getOrDefault(SeverityLevel.INFO, 0L);
            long warns = countsBySeverity.getOrDefault(SeverityLevel.WARNING, 0L);
            long errors = countsBySeverity.getOrDefault(SeverityLevel.ERROR, 0L);
            double s = base - infos * perInfoPenalty - warns * perWarnPenalty - errors * perErrPenalty;
            return Math.max(0, s);
        }
    }

    /**
     * Run checkstyle on a piece of Java code.
     * @param code the Java source code (single file)
     * @param fileNameHint file name to write (e.g., "Reconstructed.java")
     * @return Lint summary including all violations
     */
    public static LintSummary lint(String code, String fileNameHint) {
        File tempDir = null;
        File javaFile = null;
        try {
            tempDir = Files.createTempDirectory("cs-run-").toFile();
            javaFile = new File(tempDir, (fileNameHint == null || fileNameHint.isEmpty())
                    ? "Snippet.java" : fileNameHint);
            try (Writer w = new OutputStreamWriter(new FileOutputStream(javaFile), StandardCharsets.UTF_8)) {
                w.write(code);
            }

            URL googleUrl = Checker.class.getResource("/google_checks.xml");
            if (googleUrl == null) {
                throw new IllegalStateException("Cannot find /google_checks.xml in checkstyle JAR.");
            }
            InputSource is = new InputSource(googleUrl.toString());

            Properties props = new Properties();
            URL suppressions = CheckstyleRunner.class.getClassLoader().getResource("suppressions.xml");
            if (suppressions != null) {
                props.put("checkstyle.suppressions.file", suppressions.toString());
            }

            Configuration baseConfig = ConfigurationLoader.loadConfiguration(
                    is,
                    new PropertiesExpander(props),
                    ConfigurationLoader.IgnoredModulesOptions.EXECUTE
            );

            Configuration patched = cloneAndPatchIndentationTo4(baseConfig);

            Checker checker = new Checker();
            checker.setModuleClassLoader(Checker.class.getClassLoader());
            List<Violation> bag = new ArrayList<>();

            checker.addListener(new AuditListener() {
                @Override public void auditStarted(AuditEvent auditEvent) {}
                @Override public void auditFinished(AuditEvent auditEvent) {}
                @Override public void fileStarted(AuditEvent auditEvent) {}
                @Override public void fileFinished(AuditEvent auditEvent) {}

                @Override
                public void addError(AuditEvent e) {
                    String source = e.getSourceName();
                    String rule = source != null ? source.substring(source.lastIndexOf('.') + 1) : "UnknownRule";
                    bag.add(new Violation(
                            rule,
                            source,
                            e.getMessage(),
                            e.getSeverityLevel(),
                            e.getLine(),
                            e.getColumn(),
                            e.getFileName()
                    ));
                }

                @Override
                public void addException(AuditEvent e, Throwable throwable) {
                    String msg = "Checkstyle exception: " + throwable.getMessage();
                    bag.add(new Violation(
                            "CheckstyleException",
                            "exception",
                            msg,
                            SeverityLevel.ERROR,
                            e.getLine(),
                            e.getColumn(),
                            e.getFileName()
                    ));
                }
            });

            checker.configure(patched);
            checker.setCharset(StandardCharsets.UTF_8.name());

            checker.process(Collections.singletonList(javaFile));
            checker.destroy();

            return new LintSummary(bag);
        } catch (Exception ex) {
            Violation v = new Violation(
                    "RunnerError",
                    "runner",
                    ex.getClass().getSimpleName() + ": " + ex.getMessage(),
                    SeverityLevel.ERROR,
                    0, 0,
                    javaFile != null ? javaFile.getAbsolutePath() : "N/A"
            );
            return new LintSummary(Collections.singletonList(v));
        } finally {
        }
    }

    /** Recursively clone the configuration tree; replace Indentation module with 4-space version */
    private static Configuration cloneAndPatchIndentationTo4(Configuration node) throws CheckstyleException {
        String name = node.getName();

        if ("Indentation".equals(name)) {
            DefaultConfiguration indent4 = new DefaultConfiguration("Indentation");
            indent4.addAttribute("basicOffset", "4");
            indent4.addAttribute("braceAdjustment", "0");
            indent4.addAttribute("caseIndent", "4");
            indent4.addAttribute("lineWrappingIndentation", "8");
            return indent4;
        }

        DefaultConfiguration copy = new DefaultConfiguration(name);
        for (String attrName : node.getAttributeNames()) {
            copy.addAttribute(attrName, node.getAttribute(attrName));
        }
        for (Configuration child : node.getChildren()) {
            copy.addChild(cloneAndPatchIndentationTo4(child));
        }
        return copy;
    }

    /** Simple demo main method; can be removed or used for local testing. */
    public static void main(String[] args) {
        String badCode = "    @GetMapping(\"/hello\")\n" +
                "    public String hello() {\n" +
                "        return \"hello\";\n" +
                "    }";

        LintSummary sum = lint(badCode, "Demo.java");
        System.out.println("Total violations: " + sum.total);
        sum.violations.forEach(v -> System.out.println(v));
        System.out.println("Score(100 - 0.5*INFO - 1*WARN - 3*ERR): " +
                sum.score(100, 0.5, 1.0, 3.0));
    }
}
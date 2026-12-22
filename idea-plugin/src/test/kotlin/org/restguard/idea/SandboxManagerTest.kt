package org.restguard.idea

import java.nio.file.Files
import java.nio.file.Path
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class SandboxManagerTest {
    @Test fun createsSandboxOutsideProjectAndSkipsBuildOutput() {
        val temp = Files.createTempDirectory(Path.of(System.getProperty("user.dir")), "restguard-sandbox-test-")
        try {
            val source = temp.resolve("project")
            Files.createDirectories(source.resolve("src/main/java"))
            Files.createDirectories(source.resolve("target"))
            Files.writeString(source.resolve("pom.xml"), "<project/>")
            Files.writeString(source.resolve("src/main/java/Demo.java"), "class Demo {}")
            Files.writeString(source.resolve("target/generated.class"), "discard")
            val sandbox = SandboxManager(temp.resolve("sandboxes")).create(source)
            assertTrue(sandbox.startsWith(temp.resolve("sandboxes")))
            assertFalse(sandbox.startsWith(source))
            assertEquals("class Demo {}", Files.readString(sandbox.resolve("src/main/java/Demo.java")))
            assertFalse(Files.exists(sandbox.resolve("target")))
        } finally {
            temp.toFile().deleteRecursively()
        }
    }
}

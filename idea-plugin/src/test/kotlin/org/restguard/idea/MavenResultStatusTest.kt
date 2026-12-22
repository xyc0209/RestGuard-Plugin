package org.restguard.idea

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertFalse
import org.junit.Test

class MavenResultStatusTest {
    @Test fun `real build outcomes stay distinct`() {
        assertEquals("PASSED", MavenVerifier.classify("compile", true, false, 0, "BUILD SUCCESS"))
        assertEquals("PASSED", MavenVerifier.classify("test", true, false, 0, "Tests run: 5"))
        assertEquals("PASSED", MavenVerifier.classify("test", true, false, 0, "[WARNING] plugin version missing\nBUILD SUCCESS"))
        assertEquals("PASSED", MavenVerifier.classify("test", true, false, 0, "Tests are skipped."))
        assertEquals("PASSED", MavenVerifier.classify("test", true, false, 0, "Tests run: 0"))
        assertTrue(MavenVerifier.testsNotRun("Tests are skipped."))
        assertFalse(MavenVerifier.testsNotRun("Tests run: 5"))
        assertEquals("FAILED", MavenVerifier.classify("compile", true, false, 1, "BUILD FAILURE"))
        assertEquals("TIMEOUT", MavenVerifier.classify("test", false, false, null, ""))
        assertEquals("CANCELLED", MavenVerifier.classify("test", false, true, null, ""))
    }

    @Test fun `Maven output decoding preserves Chinese in UTF8 and GBK`() {
        val phrase = "编译成功"
        assertEquals(phrase, MavenVerifier.decodeOutput(phrase.toByteArray(Charsets.UTF_8), "AUTO").first)
        val gbk = phrase.toByteArray(java.nio.charset.Charset.forName("GBK"))
        assertEquals(phrase, MavenVerifier.decodeOutput(gbk, "AUTO").first)
        assertEquals("GBK", MavenVerifier.decodeOutput(gbk, "AUTO").second)
    }
}

package org.restguard.idea

import java.security.MessageDigest

/** Stable source fingerprint shared by scan, preview, apply, and revert. */
object SourceDigest {
    fun sha256(value: String): String = MessageDigest.getInstance("SHA-256")
        .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
}

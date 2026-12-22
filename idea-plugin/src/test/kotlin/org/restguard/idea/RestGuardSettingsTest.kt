package org.restguard.idea

import org.junit.Assert.assertEquals
import org.junit.Test

class RestGuardSettingsTest {
    @Test fun legacyOfflineSettingMigratesToLiveMode() {
        val settings = RestGuardSettings()
        settings.loadState(RestGuardSettings.Data(mode = "OFFLINE_MOCK", backendUrl = "http://127.0.0.1:5005"))
        assertEquals(RestGuardSettings.LIVE_MODE, settings.state.mode)
        assertEquals("http://127.0.0.1:5005", settings.state.backendUrl)
        settings.state.mode = "OFFLINE_MOCK"
        assertEquals(RestGuardSettings.LIVE_MODE, settings.state.mode)
    }
}

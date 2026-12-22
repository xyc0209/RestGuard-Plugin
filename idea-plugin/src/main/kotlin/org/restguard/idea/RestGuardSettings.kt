package org.restguard.idea

import com.intellij.openapi.components.*

@State(name = "RestGuardSettings", storages = [Storage("restguard.xml")])
class RestGuardSettings : PersistentStateComponent<RestGuardSettings.Data> {
    data class Data(
        var mode: String = LIVE_MODE, var backendUrl: String = "http://localhost:5005",
        var analysisEndpoint: String = "", var analysisModel: String = "",
        var refactorEndpoint: String = "", var refactorModel: String = "",
        var analysisTimeoutSeconds: Int = 180, var refactorTimeoutSeconds: Int = 900,
        var mavenExecutable: String = "mvn", var useWrapper: Boolean = true,
        var mavenOutputCharset: String = "AUTO",
        var mavenProfiles: String = "", var compileCommand: String = "compile", var testCommand: String = "test",
        var requireDiffPreview: Boolean = true, var enableAutomaticVerification: Boolean = false,
        var useSandbox: Boolean = true, var maxIterations: Int = 3
    )
    private var data = Data()
    override fun getState(): Data = data.apply { mode = LIVE_MODE }
    override fun loadState(state: Data) { data = state.apply { mode = LIVE_MODE } }
    companion object {
        const val LIVE_MODE = "LIVE_MODE"
        fun get(): RestGuardSettings = service()
    }
}

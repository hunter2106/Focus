plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.compose.compiler)
}

android {
    namespace = "dev.rakshit.focuslock"
    // API 37 ships as minor versions on the stable channel. Current AndroidX
    // and Compose 1.13 require 37.1 or newer, so this compiles against 37.2.
    compileSdk = 37
    compileSdkMinor = 2

    defaultConfig {
        applicationId = "dev.rakshit.focuslock"
        minSdk = 31
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
    }

    lint {
        // Lint currently reports nothing. Keeping warnings fatal is what stops
        // that drifting into a wall of noise where a real finding hides. If a
        // future dependency bump makes this unreasonable, turn it off here
        // rather than adding a baseline file full of accepted problems.
        warningsAsErrors = true
        abortOnError = true
        checkTestSources = true

        // ObsoleteSdkInt wants mipmap-anydpi-v26 renamed to mipmap-anydpi now
        // that minSdk is 31. AAPT2 then fails to find the resource at all, so
        // the suggestion is wrong here and the qualifier stays.
        disable += "ObsoleteSdkInt"

        // AndroidGradlePluginVersion fails when a newer Gradle or AGP is
        // released, which is a fact about upstream's calendar rather than
        // about this code. It turned the build red four days after a green
        // run with nothing changed in between, which is the definition of a
        // check that cannot be acted on: there is no commit that fixes it
        // and no commit that broke it.
        //
        // Upgrading is still worth doing, and is a deliberate change with
        // its own testing, not something a build should demand at the moment
        // someone else presses publish.
        disable += "AndroidGradlePluginVersion"

        // GradleDependency and NewerVersionAvailable are the same check with
        // the same problem, found the same way: a merge with green tests went
        // red on lint because the Compose BOM moved to 2026.12.00 and the
        // Kotlin Compose plugin to 2.5.0 while nobody here touched either.
        // The reasoning above applies unchanged, so they go the same way
        // rather than being argued about again.
        //
        // What is lost is a reminder, and the toml carries that instead: the
        // date the versions were checked is at the top of it, and bumping is
        // a change with its own build and its own commit.
        disable += "GradleDependency"
        disable += "NewerVersionAvailable"

        // InsecureBaseConfiguration is correct and is overridden knowingly.
        // The PC's session API is plain HTTP on the local network, and a
        // network security config cannot be narrowed to private address
        // ranges: it matches domains, and the PC's address is whatever DHCP
        // gave it today. Listing a fixed address breaks on a different
        // network, and listing a /24 as 254 entries would look narrower while
        // being more brittle.
        //
        // What is actually exposed: someone watching the same wifi could
        // capture the token and start a focus session. They could not end
        // one, because the API has no way to and ending needs root on the PC.
        //
        // The real fix is TLS with a certificate exchanged during pairing,
        // which would let this check go back on. Until that exists this is a
        // stated tradeoff rather than an oversight, which is why it is here
        // with a reason instead of buried in a lint baseline.
        disable += "InsecureBaseConfiguration"
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.service)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.kotlinx.coroutines.android)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.graphics)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(libs.junit)
    testImplementation(libs.org.json)
}

// NoEmDashTest walks every tracked file in the repository, which is an input
// Gradle cannot infer from the compiled test classes. Without declaring it the
// task is up to date whenever nothing in this module changed, so an em dash
// added to a Markdown file or to the PC side passed a local run and would have
// passed CI on a restored Gradle cache. Verified by planting one and watching
// the task report BUILD SUCCESSFUL without running.
//
// The declaration is deliberately the repository root with the build outputs
// excluded, rather than turning caching off, so the task still skips when
// genuinely nothing has changed.
tasks.withType<Test>().configureEach {
    inputs.files(
        rootProject.layout.projectDirectory.dir("..").asFileTree.matching {
            include("**/*.kt", "**/*.kts", "**/*.java", "**/*.xml", "**/*.md")
            include("**/*.toml", "**/*.properties", "**/*.pro", "**/*.txt")
            include("**/*.sh", "**/*.yml", "**/*.yaml", "**/*.py", "**/*.json")
            include("**/*.service", "**/*.cfg")
            exclude("**/build/**", "**/.gradle/**", "**/.kotlin/**", "**/.git/**")
            exclude("**/__pycache__/**", "**/.venv/**", "**/node_modules/**")
        },
    ).withPropertyName("houseStyleSources").withPathSensitivity(PathSensitivity.RELATIVE)
}

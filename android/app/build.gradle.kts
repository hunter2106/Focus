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
}

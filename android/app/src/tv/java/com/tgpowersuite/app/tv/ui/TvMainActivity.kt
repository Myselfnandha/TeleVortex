package com.tgpowersuite.app.tv.ui

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import androidx.leanback.app.BrowseSupportFragment
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.ui.ThemeManager

class TvMainActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this, TgPowerApp.instance.credentialStore)
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_tv_main)

        val fragment = TvBrowseFragment()
        supportFragmentManager.beginTransaction()
            .replace(R.id.tv_fragment_container, fragment)
            .commit()
    }
}

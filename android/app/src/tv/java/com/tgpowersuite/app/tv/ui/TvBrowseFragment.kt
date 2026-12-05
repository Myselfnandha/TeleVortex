package com.tgpowersuite.app.tv.ui

import android.content.Intent
import android.os.Bundle
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import androidx.leanback.app.BrowseSupportFragment
import androidx.leanback.widget.ArrayObjectAdapter
import androidx.leanback.widget.HeaderItem
import androidx.leanback.widget.ListRow
import androidx.leanback.widget.ListRowPresenter
import androidx.leanback.widget.Presenter
import androidx.leanback.widget.Row
import androidx.leanback.widget.RowPresenter
import androidx.leanback.widget.VerticalGridPresenter
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.ui.ThemeManager

class TvBrowseFragment : BrowseSupportFragment() {

    private val rowsAdapter = ArrayObjectAdapter(ListRowPresenter())

    override fun onActivityCreated(savedInstanceState: Bundle?) {
        super.onActivityCreated(savedInstanceState)

        // Set up headers state on UI thread
        headersState = HEADERS_ENABLED

        val activity = requireActivity()
        setBrandColor(ContextCompat.getColor(activity, R.color.suite_accent_primary))
        setSearchAffordanceColor(ContextCompat.getColor(activity, R.color.suite_accent_secondary))

        // Main presenter for grid layout
        val gridPresenter = VerticalGridPresenter()
        gridPresenter.setNumberOfColumns(4)

        // Build rows
        buildRows(gridPresenter)

        adapter = rowsAdapter
    }

    private fun buildRows(gridPresenter: VerticalGridPresenter) {
        val listRowPresenter = ListRowPresenter()

        // Row 1: Cinema
        val cinemaRow = buildRow(
            "Cinema",
            listOf("Movies", "TV Shows", "Continue Watching", "Browse Channels"),
            gridPresenter
        ) { item -> openCinemaActivity(item) }

        // Row 2: Chats
        val chatsRow = buildRow(
            "Chats",
            listOf("Conversations", "Saved Messages", "Search"),
            gridPresenter
        ) { item -> openChatsActivity(item) }

        // Row 3: Transfers
        val transfersRow = buildRow(
            "Transfers",
            listOf("Active Transfers", "History", "Watchlist", "Sniffer"),
            gridPresenter
        ) { item -> openTransfersActivity(item) }

        // Row 4: Settings
        val settingsRow = buildRow(
            "Settings",
            listOf("Theme", "API Credentials", "Turbo Pool", "Player", "Cache"),
            gridPresenter
        ) { item -> openSettingsActivity(item) }

        rowsAdapter.add(ListRow(HeaderItem(0, "Entertainment"), cinemaRow))
        rowsAdapter.add(ListRow(HeaderItem(1, "Communication"), chatsRow))
        rowsAdapter.add(ListRow(HeaderItem(2, "Transfers"), transfersRow))
        rowsAdapter.add(ListRow(HeaderItem(3, "Settings"), settingsRow))
    }

    private fun buildRow(
        title: String,
        items: List<String>,
        gridPresenter: VerticalGridPresenter,
        onItemClicked: (String) -> Unit
    ): ArrayObjectAdapter {
        val rowAdapter = ArrayObjectAdapter(TextCardPresenter())
        items.forEach { item ->
            rowAdapter.add(TvItem(item, onItemClicked))
        }
        return rowAdapter
    }

    private fun openCinemaActivity(item: String) {
        val intent = Intent(requireContext(), TvCinemaActivity::class.java)
        intent.putExtra("section", item)
        startActivity(intent)
    }

    private fun openChatsActivity(item: String) {
        val intent = Intent(requireContext(), TvChatsActivity::class.java)
        intent.putExtra("section", item)
        startActivity(intent)
    }

    private fun openTransfersActivity(item: String) {
        val intent = Intent(requireContext(), TvTransfersActivity::class.java)
        intent.putExtra("section", item)
        startActivity(intent)
    }

    private fun openSettingsActivity(item: String) {
        val intent = Intent(requireContext(), TvSettingsActivity::class.java)
        intent.putExtra("section", item)
        startActivity(intent)
    }

    /** Simple data class for TV items */
    private data class TvItem(val title: String, val onClick: (String) -> Unit)

    /** Presenter for text-based cards in TV rows */
    private class TextCardPresenter : Presenter() {
        override fun onCreateViewHolder(parent: android.view.ViewGroup): Presenter.ViewHolder {
            val view = android.widget.TextView(parent.context).apply {
                val res = parent.context.resources
                layoutParams = android.widget.FrameLayout.LayoutParams(
                    res.getDimensionPixelSize(R.dimen.tv_item_width),
                    res.getDimensionPixelSize(R.dimen.tv_item_height)
                )
                setPadding(16, 16, 16, 16)
                textSize = res.getDimension(R.dimen.tv_text_medium) / 16f
                setTextColor(ContextCompat.getColor(parent.context, R.color.suite_text_primary))
                setBackgroundResource(R.drawable.tv_card_background)
                gravity = android.view.Gravity.CENTER
            }
            return Presenter.ViewHolder(view)
        }

        override fun onBindViewHolder(viewHolder: Presenter.ViewHolder, item: Any) {
            val tvItem = item as TvItem
            val view = viewHolder.view as android.widget.TextView
            view.text = tvItem.title
            view.setOnClickListener { tvItem.onClick(tvItem.title) }
        }

        override fun onUnbindViewHolder(viewHolder: Presenter.ViewHolder) {
            val view = viewHolder.view as android.widget.TextView
            view.setOnClickListener(null)
        }
    }
}

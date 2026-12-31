# README demo. Regenerate with:  vhs assets/demo.tape   (https://github.com/charmbracelet/vhs)
# Needs `hyperdata` on PATH. The hub warms up off camera (every whale is
# scanned within two minutes), so the recording starts with full tables.

Output assets/demo.gif

Set Shell "bash"
Set FontSize 14
Set Width 1200
Set Height 760
Set Padding 14
Set Framerate 10
Set Theme "Catppuccin Mocha"
Set TypingSpeed 55ms

Hide
Type "clear" Enter
Show

Type "hyperdata --no-boot"
Sleep 600ms
Enter
Hide
Sleep 150s
Show
Sleep 2500ms

# Whales: move, open a wallet, go back
Type "2"
Sleep 1500ms
Down@250ms 4
Sleep 500ms
Enter
Sleep 2500ms
Escape
Sleep 700ms

# Closest to liquidation, then only one coin
Type "3"
Sleep 2s
Type "/"
Sleep 300ms
Type@150ms "eth"
Enter
Sleep 1500ms
Escape
Sleep 400ms

# Heatmap
Type "4"
Sleep 1500ms
Right
Sleep 2500ms

Type "7"
Sleep 2s

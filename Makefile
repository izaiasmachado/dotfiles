.PHONY: all brew zsh link macos iterm2 skills agents claude cleanup

# NOTE: always quote "$$HOME" and "$(PWD)". This repo is cloned under a
# path with spaces on at least one machine
# (/Volumes/SSD - Mac Mini M4 - Izaias/izaias-macmini), so unquoted
# references word-split into bogus args -- failing with permission
# errors on the absolute prefix and silently creating fragment-named
# directories ("-/", "Mac/", "Mini/", ...) at the repo root.

all: brew zsh link macos iterm2 skills agents claude cleanup

brew:
	@command -v brew >/dev/null || /bin/bash -c "$$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
	brew bundle --file=./Brewfile

zsh:
	@[ -d "$$HOME/.oh-my-zsh" ] || sh -c "$$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended
	@mkdir -p "$$HOME/.oh-my-zsh/custom/plugins"
	@[ -d "$$HOME/.oh-my-zsh/custom/plugins/zsh-autosuggestions" ] || git clone --depth=1 https://github.com/zsh-users/zsh-autosuggestions "$$HOME/.oh-my-zsh/custom/plugins/zsh-autosuggestions"
	@[ -d "$$HOME/.oh-my-zsh/custom/plugins/zsh-syntax-highlighting" ] || git clone --depth=1 https://github.com/zsh-users/zsh-syntax-highlighting "$$HOME/.oh-my-zsh/custom/plugins/zsh-syntax-highlighting"
	@[ -d "$$HOME/.oh-my-zsh/custom/plugins/fzf-tab" ] || git clone --depth=1 https://github.com/Aloxaf/fzf-tab "$$HOME/.oh-my-zsh/custom/plugins/fzf-tab"

link:
	ln -sfn "$(PWD)/zsh/.zshrc" "$$HOME/.zshrc"
	ln -sfn "$(PWD)/git/.gitignore_global" "$$HOME/.gitignore_global"
	git config --global core.excludesfile "$$HOME/.gitignore_global"

macos:
	bash ./macos.sh

iterm2:
	defaults write com.googlecode.iterm2 PrefsCustomFolder -string "$(PWD)/iterm2"
	defaults write com.googlecode.iterm2 LoadPrefsFromCustomFolder -bool true

skills:
	@mkdir -p "$$HOME/.codex/skills" "$$HOME/.claude/skills"
	@find skills -type f -path '*/scripts/*' -exec sh -c 'head -c2 "$$1" | grep -q "^#!" && chmod +x "$$1"' _ {} \;
	@for s in skills/*/; do \
		name=$$(basename $$s); \
		rsync -a --delete "$$s" "$$HOME/.codex/skills/$$name/"; \
		rsync -a --delete "$$s" "$$HOME/.claude/skills/$$name/"; \
	done

agents:
	@mkdir -p "$$HOME/.codex" "$$HOME/.claude"
	ln -sfn "$(PWD)/AGENTS.md" "$$HOME/.codex/AGENTS.md"
	ln -sfn "$(PWD)/AGENTS.md" "$$HOME/.claude/CLAUDE.md"

claude:
	@mkdir -p "$$HOME/.claude"
	ln -sfn "$(PWD)/claude/settings.json" "$$HOME/.claude/settings.json"

CLEANUP_PLIST := $$HOME/Library/LaunchAgents/dev.dotfiles.daily-cleanup.plist

cleanup:
	@mkdir -p "$$HOME/Library/LaunchAgents" "$$HOME/Library/Logs/dotfiles"
	@chmod +x cleanup/daily-cleanup.sh
	sed -e "s|__SCRIPT__|$(PWD)/cleanup/daily-cleanup.sh|" -e "s|__LOG__|$$HOME/Library/Logs/dotfiles/daily-cleanup.log|" cleanup/daily-cleanup.plist > "$(CLEANUP_PLIST)"
	@launchctl bootout "gui/$$(id -u)/dev.dotfiles.daily-cleanup" 2>/dev/null || true
	launchctl bootstrap "gui/$$(id -u)" "$(CLEANUP_PLIST)"

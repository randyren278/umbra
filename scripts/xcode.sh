#!/bin/zsh
# Prints DEVELOPER_DIR=<the Xcode under /Applications whose build xcode.env pins>, whatever its folder is called
# (Xcode.app here, Xcode_27.2.app on an image), or fails naming the build.
set -eu
build=${$(grep '^XCODE_BUILD=' ${0:A:h:h}/xcode.env)#*=}
for app in /Applications/Xcode*.app(N); do
    if [[ $(/usr/libexec/PlistBuddy -c 'Print :ProductBuildVersion' $app/Contents/version.plist 2>/dev/null) == $build ]]; then
        print DEVELOPER_DIR=$app/Contents/Developer
        exit 0
    fi
done
print -u2 "xcode.sh: no Xcode build $build under /Applications (xcode.env)"
exit 1

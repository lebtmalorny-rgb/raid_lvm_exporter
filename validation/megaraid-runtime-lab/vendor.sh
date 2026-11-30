#!/bin/sh
[ "$#" = 5 ] && [ "$2/$3/$4/$5" = "show/all/J/nolog" ] || exit 2
case "$1" in
    /call) cat /opt/controllers.json ;;
    /call/vall) cat /opt/volumes.json ;;
    *) exit 2 ;;
esac

#!/usr/bin/env bash
# Downloads the MobileNet-SSD files the bounding boxes need into models/.
# Sources are listed in model_sources.txt. Run it on the Pi: ./get_models.sh

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p models

# OpenCV is not part of setup_pi.sh.
/usr/bin/python3 -c "import cv2" 2>/dev/null || sudo apt install -y python3-opencv

# fetch <file name> <minimum bytes>
fetch() {
    local name="$1" min="$2" url
    if [ -f "models/${name}" ] && [ "$(stat -c %s "models/${name}")" -ge "$min" ]; then
        echo "Already have ${name}"
        return 0
    fi
    while read -r url; do
        echo "Trying ${url}"
        # A size check catches HTML error pages saved as the file.
        if curl -fsSL --max-time 180 -o "models/${name}.part" "$url" \
            && [ "$(stat -c %s "models/${name}.part")" -ge "$min" ]; then
            mv "models/${name}.part" "models/${name}"
            echo "Saved ${name}"
            return 0
        fi
        rm -f "models/${name}.part"
    done < <(awk -v n="$name" '$1 == n { print $2 }' model_sources.txt)
    echo "Could not download ${name}. Put it in $(pwd)/models/ by hand." >&2
    return 1
}

# The caffemodel has batch norm folded in, so a prototxt that still lists
# BatchNorm layers makes OpenCV fail on every frame.
if [ -f models/MobileNetSSD_deploy.prototxt ] && grep -q BatchNorm models/MobileNetSSD_deploy.prototxt; then
    echo "Replacing a prototxt that does not match the caffemodel"
    rm -f models/MobileNetSSD_deploy.prototxt
fi

fetch MobileNetSSD_deploy.prototxt 1000
fetch MobileNetSSD_deploy.caffemodel 10000000

if grep -q BatchNorm models/MobileNetSSD_deploy.prototxt; then
    echo "The downloaded prototxt still has BatchNorm layers; it needs the merged version." >&2
    exit 1
fi

# The detector only looks for the files when capture starts.
if systemctl is-active --quiet capture 2>/dev/null; then
    sudo systemctl restart capture
    echo "Restarted capture."
fi
echo "Done. Turn on the bounding boxes toggle on the dashboard's live view."

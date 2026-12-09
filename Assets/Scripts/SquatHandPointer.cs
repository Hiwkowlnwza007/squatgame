using System.Collections.Generic;
using TMPro;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

public sealed class SquatHandPointer : MonoBehaviour
{
    private const float HoldSeconds = 0.85f;
    private const float PacketTimeout = 0.5f;
    private const float CursorGrace = 0.65f;
    private const float ReleaseSeconds = 0.22f;
    // Keep Unity's dwell area above the original detector's Quit button.
    private const float Top = 0.07f;
    private const float Bottom = 0.57f;
    private const float QuitGuardSeconds = 0.30f;
    private static bool mustRelease;
    private static Vector2 lastClick;

    private readonly List<RaycastResult> hits = new List<RaycastResult>();
    private RectTransform canvasRect;
    private RectTransform cursor;
    private RectTransform progress;
    private TMP_Text hint;
    private Transform allowedButtons;
    private PointerEventData pointerEvent;
    private Button hovered;
    private Vector2 position;
    private float lastPacket = float.NegativeInfinity;
    private float latestActive = float.NegativeInfinity;
    private float hoverStarted;
    private float lastPause = float.NegativeInfinity;
    private float quitZoneEntered = float.PositiveInfinity;
    private float handLoweredAt = float.PositiveInfinity;
    private bool pointerSuspended;
    private bool menuOpen;
    private bool trackingActive;
    private bool hasThaiFont;
    private string detectorState;

    public bool HasRecentPackets => Time.unscaledTime - lastPacket <= PacketTimeout;
    public bool IsSuspended => pointerSuspended;
    private string PointHint => hasThaiFont ? "ยกมือข้างเดียว ชี้ค้างเพื่อเลือกปุ่ม"
        : "Raise one hand and hold over a button";
    private string RecoveryHint => hasThaiFont ? "กางแขนเป็นตัว T หรือยกสองมือชิดกันเหนือหัว เพื่อเรียกเคอร์เซอร์"
        : "Make a T or bring both hands together overhead to restore the cursor";

    public static SquatHandPointer Create(Canvas canvas, TMP_FontAsset font, Transform allowedButtons = null)
    {
        SquatHandPointer pointer = canvas.gameObject.AddComponent<SquatHandPointer>();
        pointer.canvasRect = (RectTransform)canvas.transform;
        pointer.allowedButtons = allowedButtons;
        pointer.cursor = pointer.CreateGraphic(canvas.transform, "Hand cursor", new Vector2(18, 18),
            new Color(0.11f, 0.90f, 0.82f));
        pointer.cursor.localRotation = Quaternion.Euler(0, 0, 45);
        RectTransform track = pointer.CreateGraphic(pointer.cursor, "Hold progress background",
            new Vector2(38, 6), new Color(0.04f, 0.12f, 0.16f));
        track.localRotation = Quaternion.Euler(0, 0, -45);
        track.anchoredPosition = new Vector2(15, -15);
        pointer.progress = pointer.CreateGraphic(track, "Hold progress", new Vector2(0, 4),
            new Color(0.11f, 0.90f, 0.82f));
        pointer.progress.anchorMin = pointer.progress.anchorMax = new Vector2(0, 0.5f);
        pointer.progress.pivot = new Vector2(0, 0.5f);
        pointer.progress.anchoredPosition = new Vector2(1, 0);

        var label = new GameObject("Hand control hint", typeof(RectTransform), typeof(TextMeshProUGUI));
        label.transform.SetParent(canvas.transform, false);
        pointer.hint = label.GetComponent<TextMeshProUGUI>();
        pointer.hint.font = font;
        pointer.hasThaiFont = font.name.Contains("K2D");
        pointer.hint.fontSize = 22;
        pointer.hint.enableAutoSizing = true;
        pointer.hint.fontSizeMin = 15;
        pointer.hint.fontSizeMax = 22;
        pointer.hint.alignment = TextAlignmentOptions.Center;
        pointer.hint.raycastTarget = false;
        RectTransform labelRect = pointer.hint.rectTransform;
        bool battleMenu = allowedButtons != null;
        labelRect.anchorMin = labelRect.anchorMax = new Vector2(battleMenu ? 0 : 0.5f, 0);
        labelRect.anchoredPosition = new Vector2(battleMenu ? 143 : 0, battleMenu ? 25 : 26);
        labelRect.sizeDelta = new Vector2(battleMenu ? 260 : 760, 48);
        pointer.hint.text = pointer.PointHint;
        pointer.SetMenuOpen(false);
        return pointer;
    }

    public void SetMenuOpen(bool open)
    {
        if (menuOpen != open)
        {
            latestActive = float.NegativeInfinity;
            lastPacket = float.NegativeInfinity;
            trackingActive = false;
            pointerSuspended = false;
            quitZoneEntered = float.PositiveInfinity;
        }

        menuOpen = open;
        hint.gameObject.SetActive(open);
        if (!open)
            HideCursor();
    }

    public void PauseForMenu()
    {
        if (SquatCameraControl.ExternalMenuActive || detectorState == "PREP" || detectorState == "CALIBRATE" ||
            !menuOpen || pointerSuspended || Time.unscaledTime - lastPause < 0.75f)
            return;

        lastPause = Time.unscaledTime;
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"pause\"}");
    }

    public void SetHint(string message)
    {
        hint.text = message ?? PointHint;
    }

    public void ReceiveDetectorSignal(string type, string state, string gesture)
    {
        if (!string.IsNullOrEmpty(state))
            detectorState = state;

        if (SquatCameraControl.ExternalMenuActive)
        {
            if (type == "gesture" && gesture == "start" && detectorState == "PAUSED")
                SquatPracticeReceiver.SendCommand("{\"cmd\":\"resume\"}");
            else if (type == "gesture" && gesture == "pause" &&
                (detectorState == "PLAY" || detectorState == "LOST" ||
                    detectorState == "PREP" || detectorState == "CALIBRATE"))
                SquatPracticeReceiver.SendCommand("{\"cmd\":\"pause\"}");
            return;
        }

        if (!menuOpen)
            return;

        if (type == "summary" ||
            (type == "state" && (state == "PREP" || state == "CALIBRATE")))
        {
            pointerSuspended = false;
            quitZoneEntered = float.PositiveInfinity;
        }

        if (type == "gesture" && (gesture == "pause" || gesture == "start") &&
            (pointerSuspended || !HasRecentPackets))
        {
            pointerSuspended = false;
            quitZoneEntered = float.PositiveInfinity;
            lastPause = float.NegativeInfinity;
            hint.text = PointHint;
            PauseForMenu();
        }
    }

    public void Receive(bool active, float x, float y)
    {
        lastPacket = Time.unscaledTime;
        if (!menuOpen)
            return;

        if (!active)
        {
            if (float.IsPositiveInfinity(handLoweredAt))
                handLoweredAt = Time.unscaledTime;
            if (Time.unscaledTime - handLoweredAt >= ReleaseSeconds)
                mustRelease = false;
            pointerSuspended = false;
            quitZoneEntered = float.PositiveInfinity;
            trackingActive = false;
            if (!SquatCameraControl.ExternalMenuActive)
                hint.text = PointHint;
            hovered = null;
            return;
        }

        if (x < 0 || x > 1 || y < 0 || y > 1 || float.IsNaN(x) || float.IsNaN(y))
            return;

        handLoweredAt = float.PositiveInfinity;
        trackingActive = true;
        if (SquatCameraControl.ExternalMenuActive)
        {
            pointerSuspended = false;
            quitZoneEntered = float.PositiveInfinity;
            position = new Vector2(x, 1f - y);
            latestActive = Time.unscaledTime;
            return;
        }

        if (Time.unscaledTime - latestActive > PacketTimeout)
            quitZoneEntered = float.PositiveInfinity;

        if (x >= 0.28f && x <= 0.72f && y >= 0.58f && y <= 0.76f)
        {
            if (float.IsPositiveInfinity(quitZoneEntered))
                quitZoneEntered = Time.unscaledTime;
            if (!pointerSuspended && Time.unscaledTime - quitZoneEntered >= QuitGuardSeconds)
            {
                // Leave the detector's native menu before its own Quit dwell completes.
                SquatPracticeReceiver.SendCommand("{\"cmd\":\"resume\"}");
                pointerSuspended = true;
            }
            hint.text = pointerSuspended ? RecoveryHint
                : hasThaiFont ? "ยกมือสูงขึ้นอีกนิด" : "Move your raised hand a little higher";
        }
        else
        {
            quitZoneEntered = float.PositiveInfinity;
            pointerSuspended = false;
            hint.text = PointHint;
        }

        position = new Vector2(x, 1f - Mathf.InverseLerp(Top, Bottom, y));
        latestActive = Time.unscaledTime;
    }

    private void Update()
    {
        float pointerAge = Time.unscaledTime - latestActive;
        if (!menuOpen || pointerAge > CursorGrace || EventSystem.current == null)
        {
            HideCursor();
            return;
        }

        cursor.gameObject.SetActive(true);
        cursor.SetAsLastSibling();
        Rect rect = canvasRect.rect;
        cursor.anchoredPosition = new Vector2((position.x - 0.5f) * rect.width,
            (position.y - 0.5f) * rect.height);

        if (mustRelease && Vector2.Distance(position, lastClick) > 0.08f)
            mustRelease = false;

        Button target = trackingActive && pointerAge <= PacketTimeout &&
            float.IsPositiveInfinity(quitZoneEntered) && !pointerSuspended ? GetButton() : null;
        if (target != hovered || mustRelease)
        {
            hovered = target;
            hoverStarted = Time.unscaledTime;
        }
        float fill = hovered == null || mustRelease ? 0 :
            Mathf.Clamp01((Time.unscaledTime - hoverStarted) / HoldSeconds);
        progress.sizeDelta = new Vector2(36f * fill, 4f);
        if (fill >= 1f)
        {
            mustRelease = true;
            lastClick = position;
            hovered.onClick.Invoke();
        }
    }

    private Button GetButton()
    {
        EventSystem events = EventSystem.current;
        if (pointerEvent == null)
            pointerEvent = new PointerEventData(events);
        pointerEvent.position = new Vector2(position.x * Screen.width, position.y * Screen.height);
        hits.Clear();
        events.RaycastAll(pointerEvent, hits);
        if (hits.Count == 0)
            return null;

        Button button = hits[0].gameObject.GetComponentInParent<Button>();
        return button != null && button.IsActive() && button.IsInteractable() &&
            (allowedButtons == null || button.transform.IsChildOf(allowedButtons)) ? button : null;
    }

    private RectTransform CreateGraphic(Transform parent, string objectName, Vector2 size, Color color)
    {
        var obj = new GameObject(objectName, typeof(RectTransform), typeof(Image));
        obj.transform.SetParent(parent, false);
        Image image = obj.GetComponent<Image>();
        image.raycastTarget = false;
        image.color = color;
        image.rectTransform.sizeDelta = size;
        return image.rectTransform;
    }

    private void HideCursor()
    {
        hovered = null;
        if (cursor != null)
            cursor.gameObject.SetActive(false);
    }
}

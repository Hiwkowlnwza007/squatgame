using TMPro;
using UnityEngine;
using UnityEngine.UI;

public static class SquatCameraOrientation
{
    private const string RotationSetting = "Squat.CameraPreviewQuarterTurns";

    public static int QuarterTurns => PlayerPrefs.GetInt(RotationSetting, 1) & 3;

    public static Vector2 FitFrame(Vector2 frame, int width, int height, int quarterTurns)
    {
        bool sideways = (quarterTurns & 1) != 0;
        float scale = Mathf.Min(frame.x / (sideways ? height : width),
            frame.y / (sideways ? width : height));
        return new Vector2(width * scale, height * scale);
    }

    public static void AddRotationToggle(Transform parent, TMP_FontAsset font, Vector2 position, Vector2 size)
    {
        var control = new GameObject("Camera direction", typeof(RectTransform), typeof(Image), typeof(Button));
        var rect = (RectTransform)control.transform;
        rect.SetParent(parent, false);
        rect.anchorMin = rect.anchorMax = rect.pivot = Vector2.one;
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
        Image background = control.GetComponent<Image>();
        background.color = new Color(0.14f, 0.30f, 0.43f);
        Button button = control.GetComponent<Button>();
        button.targetGraphic = background;

        var textObject = new GameObject("Label", typeof(RectTransform), typeof(TextMeshProUGUI));
        textObject.transform.SetParent(rect, false);
        var text = textObject.GetComponent<TextMeshProUGUI>();
        text.font = font;
        text.fontSize = 15;
        text.alignment = TextAlignmentOptions.Center;
        text.raycastTarget = false;
        RectTransform labelRect = text.rectTransform;
        labelRect.anchorMin = Vector2.zero;
        labelRect.anchorMax = Vector2.one;
        labelRect.offsetMin = labelRect.offsetMax = Vector2.zero;
        text.text = $"Rotate {QuarterTurns * 90}°";
        button.onClick.AddListener(() =>
        {
            PlayerPrefs.SetInt(RotationSetting, (QuarterTurns + 1) & 3);
            PlayerPrefs.Save();
            text.text = $"Rotate {QuarterTurns * 90}°";
            if (SquatCameraControl.ExternalMenuActive)
                SquatPracticeReceiver.SendCommand($"{{\"cmd\":\"set_rotate\",\"deg\":{QuarterTurns * 90}}}");
        });
    }
}

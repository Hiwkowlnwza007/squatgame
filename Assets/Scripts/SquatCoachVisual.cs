using UnityEngine;
using UnityEngine.UI;

public static class SquatCoachVisual
{
    public static bool AddPortrait(RectTransform panel)
    {
        Sprite[] portraits = Resources.LoadAll<Sprite>("Robot");
        if (portraits.Length == 0)
            return false;

        var portrait = new GameObject("Squat coach", typeof(RectTransform), typeof(Image));
        portrait.transform.SetParent(panel, false);
        var image = portrait.GetComponent<Image>();
        image.sprite = portraits[0];
        image.preserveAspect = true;
        image.raycastTarget = false;

        RectTransform rect = image.rectTransform;
        rect.anchorMin = rect.anchorMax = new Vector2(0, 0.5f);
        rect.pivot = new Vector2(0, 0.5f);
        rect.anchoredPosition = new Vector2(14, 0);
        rect.sizeDelta = new Vector2(54, 54);
        return true;
    }
}

using System;
using System.Collections.Generic;
using System.IO;
using TMPro;
using UnityEngine;
using UnityEngine.UI;
using UnityEngine.Video;

public sealed class SquatClipReview : MonoBehaviour
{
    private const float ClipWaitSeconds = 120f;
    private const float PrepareWaitSeconds = 15f;

    [Serializable]
    private sealed class ClipIndex
    {
        public ClipEntry[] entries;
    }

    [Serializable]
    private sealed class ClipEntry
    {
        public int rep_id;
        public string path;
    }

    private sealed class ReviewClip
    {
        public int repId;
        public string path;
        public bool finished;
        public bool failed;
    }

    private readonly List<ReviewClip> clips = new List<ReviewClip>();
    private readonly List<ReviewClip> playlist = new List<ReviewClip>();
    private GameObject page;
    private TMP_Text summary;
    private TMP_Text caption;
    private RawImage preview;
    private AspectRatioFitter aspectRatio;
    private Button reviewButton;
    private Button nextButton;
    private VideoPlayer video;
    private bool reviewingSet;
    private bool preparing;
    private bool waitingForNextClip;
    private float waitUntil;
    private float pollAt;
    private float prepareUntil;
    private int currentClip;

    public void Initialize(Transform resultPanel, TMP_FontAsset menuFont, TMP_FontAsset statusFont)
    {
        summary = CreateText(resultPanel, statusFont, 24);
        summary.enableAutoSizing = true;
        summary.fontSizeMin = 16;
        summary.fontSizeMax = 24;
        Place(summary.rectTransform, new Vector2(0, -144), new Vector2(560, 40));
        reviewButton = CreateButton(resultPanel, menuFont, "Review squats",
            new Vector2(0, -187), OpenReview);

        RectTransform overlay = CreateRect(resultPanel, "Squat review");
        overlay.anchorMin = Vector2.zero;
        overlay.anchorMax = Vector2.one;
        overlay.offsetMin = overlay.offsetMax = Vector2.zero;
        overlay.gameObject.AddComponent<Image>().color = new Color(0.04f, 0.06f, 0.09f);
        page = overlay.gameObject;

        caption = CreateText(overlay, menuFont, 28);
        caption.rectTransform.anchorMin = caption.rectTransform.anchorMax = new Vector2(0.5f, 1);
        Place(caption.rectTransform, new Vector2(0, -28), new Vector2(660, 48));

        RectTransform frame = CreateRect(overlay, "Video frame");
        frame.anchorMin = Vector2.zero;
        frame.anchorMax = Vector2.one;
        frame.offsetMin = new Vector2(24, 64);
        frame.offsetMax = new Vector2(-24, -58);
        RectTransform image = CreateRect(frame, "Squat video");
        preview = image.gameObject.AddComponent<RawImage>();
        preview.raycastTarget = false;
        preview.enabled = false;
        aspectRatio = image.gameObject.AddComponent<AspectRatioFitter>();
        aspectRatio.aspectMode = AspectRatioFitter.AspectMode.FitInParent;

        Button back = CreateButton(overlay, menuFont, "Back to results",
            new Vector2(-104, 30), CloseReview);
        nextButton = CreateButton(overlay, menuFont, "Next clip",
            new Vector2(104, 30), NextClip);
        foreach (Button button in new[] { back, nextButton })
        {
            RectTransform rect = (RectTransform)button.transform;
            rect.anchorMin = rect.anchorMax = new Vector2(0.5f, 0);
        }

        video = gameObject.AddComponent<VideoPlayer>();
        video.playOnAwake = false;
        video.renderMode = VideoRenderMode.APIOnly;
        video.audioOutputMode = VideoAudioOutputMode.None;
        video.prepareCompleted += OnPrepared;
        video.errorReceived += OnPlaybackError;
        video.loopPointReached += OnClipEnded;
        page.SetActive(false);
    }

    public void AddPending(int repId, string path)
    {
        if (!IsLocalMp4(path))
            return;

        clips.Add(new ReviewClip { repId = repId, path = path });
    }

    public void MarkReady(int repId, string path, bool failed)
    {
        foreach (ReviewClip clip in clips)
        {
            if (clip.finished || clip.repId != repId ||
                (!string.IsNullOrEmpty(path) &&
                    !string.Equals(path, clip.path, StringComparison.OrdinalIgnoreCase)))
                continue;

            if (failed)
            {
                clip.failed = true;
                clip.finished = true;
            }
            else if (File.Exists(path))
            {
                clip.finished = true;
                playlist.Add(clip);
            }

            if (reviewingSet)
                RefreshSummary();
            break;
        }
    }

    public void ResetSet()
    {
        CloseReview();
        clips.Clear();
        playlist.Clear();
        reviewingSet = false;
        reviewButton.gameObject.SetActive(false);
        summary.text = "";
    }

    public void ShowSummary()
    {
        if (clips.Count == 0)
            return;

        reviewingSet = true;
        waitUntil = Time.unscaledTime + ClipWaitSeconds;
        RefreshSummary();
    }

    private void Update()
    {
        if (reviewingSet && Time.unscaledTime >= pollAt)
            RefreshSummary();

        if (preparing && Time.unscaledTime >= prepareUntil)
            OnPlaybackError(video, "Video preparation timed out.");

        if (video.isPlaying && !preview.enabled)
            SetPreviewTexture(video.texture);
    }

    private void RefreshSummary()
    {
        pollAt = Time.unscaledTime + 1f;
        int pending = 0;
        int failed = 0;
        foreach (ReviewClip clip in clips)
        {
            if (clip.failed)
                failed++;
            if (clip.finished)
                continue;

            if (IsIndexed(clip))
            {
                clip.finished = true;
                playlist.Add(clip);
            }
            else if (Time.unscaledTime < waitUntil)
            {
                pending++;
            }
            else
            {
                clip.finished = true;
            }
        }

        reviewingSet = pending > 0;
        reviewButton.gameObject.SetActive(playlist.Count > 0);
        if (reviewingSet)
        {
            summary.text = playlist.Count == 0
                ? $"กำลังเตรียมคลิป {pending} รายการ"
                : $"คลิปพร้อม {playlist.Count} · กำลังเตรียม {pending}";
        }
        else
        {
            summary.text = playlist.Count == 0 ? "" : $"คลิปพร้อม {playlist.Count}/{clips.Count}";
            if (failed == 0 && playlist.Count == 0)
                summary.text = "ยังเปิดคลิปย้อนหลังไม่ได้";
        }
        if (failed > 0)
            summary.text += (summary.text.Length == 0 ? "" : " · ") + $"สร้างคลิปไม่สำเร็จ {failed} รายการ";

        if (waitingForNextClip && (currentClip < playlist.Count || !reviewingSet))
            ShowCurrentClip();
    }

    private static bool IsIndexed(ReviewClip clip)
    {
        if (!File.Exists(clip.path))
            return false;

        try
        {
            string indexPath = Path.Combine(Path.GetDirectoryName(clip.path), "index.json");
            string json = File.ReadAllText(indexPath);
            ClipIndex index = JsonUtility.FromJson<ClipIndex>("{\"entries\":" + json + "}");
            return index?.entries != null && Array.Exists(index.entries,
                entry => entry != null && entry.rep_id == clip.repId &&
                    string.Equals(entry.path, clip.path, StringComparison.OrdinalIgnoreCase));
        }
        catch (Exception exception) when (exception is IOException ||
            exception is UnauthorizedAccessException || exception is ArgumentException)
        {
            return false;
        }
    }

    private static bool IsLocalMp4(string path)
    {
        return !string.IsNullOrEmpty(path) && path.Length > 3 && char.IsLetter(path[0]) && path[1] == ':' &&
            (path[2] == '\\' || path[2] == '/') &&
            path.EndsWith(".mp4", StringComparison.OrdinalIgnoreCase);
    }

    private void OpenReview()
    {
        currentClip = 0;
        page.SetActive(true);
        ShowCurrentClip();
    }

    private void CloseReview()
    {
        preparing = false;
        waitingForNextClip = false;
        video.Stop();
        SetPreviewTexture(null);
        page.SetActive(false);
    }

    private void NextClip()
    {
        currentClip++;
        ShowCurrentClip();
    }

    private void ShowCurrentClip()
    {
        preparing = false;
        video.Stop();
        SetPreviewTexture(null);
        waitingForNextClip = currentClip >= playlist.Count;
        nextButton.interactable = !waitingForNextClip;
        if (waitingForNextClip)
        {
            if (reviewingSet)
                caption.text = "Preparing the next clip…";
            else
                CloseReview();
            return;
        }

        caption.text = $"Loading clip {currentClip + 1}…";
        preparing = true;
        prepareUntil = Time.unscaledTime + PrepareWaitSeconds;
        video.url = playlist[currentClip].path;
        video.Prepare();
    }

    private void OnPrepared(VideoPlayer player)
    {
        if (!preparing)
            return;

        preparing = false;
        if (player.height > 0)
            aspectRatio.aspectRatio = (float)player.width / player.height;
        SetPreviewTexture(player.texture);
        caption.text = $"Squat review · Clip {currentClip + 1}";
        player.Play();
    }

    private void OnClipEnded(VideoPlayer player)
    {
        if (page.activeInHierarchy && !waitingForNextClip)
            NextClip();
    }

    private void OnPlaybackError(VideoPlayer player, string message)
    {
        if (!page.activeInHierarchy || waitingForNextClip)
            return;

        preparing = false;
        player.Stop();
        SetPreviewTexture(null);
        caption.text = $"Clip {currentClip + 1} could not play";
        Debug.LogWarning(message);
    }

    private void SetPreviewTexture(Texture texture)
    {
        preview.texture = texture;
        preview.enabled = texture != null;
    }

    private static Button CreateButton(Transform parent, TMP_FontAsset font, string label,
        Vector2 position, UnityEngine.Events.UnityAction action)
    {
        RectTransform rect = CreateRect(parent, label);
        Place(rect, position, new Vector2(184, 36));
        Image image = rect.gameObject.AddComponent<Image>();
        image.color = new Color(0.15f, 0.32f, 0.46f);
        Button button = rect.gameObject.AddComponent<Button>();
        button.targetGraphic = image;
        button.onClick.AddListener(action);
        TMP_Text text = CreateText(rect, font, 24);
        text.text = label;
        Place(text.rectTransform, Vector2.zero, rect.sizeDelta);
        return button;
    }

    private static TMP_Text CreateText(Transform parent, TMP_FontAsset font, float size)
    {
        var text = CreateRect(parent, "Text").gameObject.AddComponent<TextMeshProUGUI>();
        text.font = font;
        text.fontSize = size;
        text.alignment = TextAlignmentOptions.Center;
        text.raycastTarget = false;
        return text;
    }

    private static RectTransform CreateRect(Transform parent, string name)
    {
        var rect = (RectTransform)new GameObject(name, typeof(RectTransform)).transform;
        rect.SetParent(parent, false);
        rect.anchorMin = rect.anchorMax = new Vector2(0.5f, 0.5f);
        return rect;
    }

    private static void Place(RectTransform rect, Vector2 position, Vector2 size)
    {
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
    }
}

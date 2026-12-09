using System;
using System.Collections;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

public sealed class SquatCameraPreview : MonoBehaviour
{
    private const string PreviewUrl = "http://127.0.0.1:8766/preview.jpg";
    private static readonly HttpClient Client = new HttpClient(new HttpClientHandler { UseProxy = false })
    {
        Timeout = TimeSpan.FromSeconds(1.5)
    };

    private RawImage image;
    private RectTransform viewport;
    private TMP_Text label;
    private Texture2D texture;
    private CancellationTokenSource cancellation;
    private bool hasFrame;
    public event Action<Texture2D, int> FrameReady;
    public event Action PreviewInterrupted;

    public static SquatCameraPreview CreateFrameSource(Transform parent)
    {
        var source = new GameObject("Battle camera frames");
        source.SetActive(false);
        source.transform.SetParent(parent, false);
        return source.AddComponent<SquatCameraPreview>();
    }

    public static SquatCameraPreview Create(Transform parent, TMP_FontAsset font,
        Vector2 anchor, Vector2 position, Vector2 size)
    {
        var panel = new GameObject("Live camera", typeof(RectTransform), typeof(Image));
        panel.SetActive(false);
        RectTransform rect = (RectTransform)panel.transform;
        rect.SetParent(parent, false);
        rect.anchorMin = rect.anchorMax = anchor;
        rect.pivot = new Vector2(0.5f, 1);
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
        Image background = panel.GetComponent<Image>();
        background.color = new Color(0.04f, 0.06f, 0.09f, 0.96f);
        background.raycastTarget = false;

        SquatCameraPreview preview = panel.AddComponent<SquatCameraPreview>();
        RectTransform frame = CreateRect(rect, "Camera frame");
        preview.viewport = frame;
        frame.offsetMin = new Vector2(6, 6);
        frame.offsetMax = new Vector2(-6, -34);
        RectTransform picture = CreateRect(frame, "Camera picture");
        picture.anchorMin = picture.anchorMax = new Vector2(0.5f, 0.5f);
        picture.anchoredPosition = Vector2.zero;
        preview.image = picture.gameObject.AddComponent<RawImage>();
        preview.image.raycastTarget = false;
        preview.image.enabled = false;

        RectTransform heading = CreateRect(rect, "Camera status");
        heading.anchorMin = new Vector2(0, 1);
        heading.offsetMin = new Vector2(8, -33);
        heading.offsetMax = new Vector2(-90, -2);
        preview.label = heading.gameObject.AddComponent<TextMeshProUGUI>();
        preview.label.font = font;
        preview.label.fontSize = 18;
        preview.label.alignment = TextAlignmentOptions.MidlineLeft;
        preview.label.raycastTarget = false;
        SquatCameraOrientation.AddRotationToggle(rect, font, new Vector2(-5, -3), new Vector2(80, 27));
        return preview;
    }

    private static RectTransform CreateRect(Transform parent, string objectName)
    {
        var rect = (RectTransform)new GameObject(objectName, typeof(RectTransform)).transform;
        rect.SetParent(parent, false);
        rect.anchorMin = Vector2.zero;
        rect.anchorMax = Vector2.one;
        rect.offsetMin = rect.offsetMax = Vector2.zero;
        return rect;
    }

    private void OnEnable()
    {
        cancellation = new CancellationTokenSource();
        if (label != null)
            label.text = "Waiting for camera";
        StartCoroutine(ReadFrames(cancellation.Token));
    }

    private void OnDisable()
    {
        StopAllCoroutines();
        cancellation.Cancel();
        cancellation.Dispose();
        cancellation = null;
        hasFrame = false;
        if (image != null)
        {
            image.enabled = false;
            image.texture = null;
        }
        if (texture != null)
            Destroy(texture);
        texture = null;
    }

    private IEnumerator ReadFrames(CancellationToken token)
    {
        var frameDelay = new WaitForSecondsRealtime(0.08f);
        var reconnectDelay = new WaitForSecondsRealtime(0.35f);
        while (!token.IsCancellationRequested)
        {
            Task<byte[]> request = GetFrame(token);
            yield return new WaitUntil(() => request.IsCompleted);
            byte[] frame = request.Result;
            if (frame != null)
            {
                if (texture == null)
                    texture = new Texture2D(2, 2, TextureFormat.RGB24, false);

                if (texture.LoadImage(frame))
                {
                    int rotation = SquatCameraOrientation.QuarterTurns;
                    if (image != null)
                    {
                        image.rectTransform.localEulerAngles = new Vector3(0f, 0f, -90f * rotation);
                        image.rectTransform.sizeDelta = SquatCameraOrientation.FitFrame(
                            viewport.rect.size, texture.width, texture.height, rotation);
                        image.texture = texture;
                        image.enabled = true;
                        label.text = "Live camera";
                    }
                    if (!hasFrame)
                        Debug.Log($"Squat camera preview connected ({texture.width} × {texture.height}).");
                    hasFrame = true;
                    FrameReady?.Invoke(texture, rotation);
                    yield return frameDelay;
                    continue;
                }
            }

            if (image != null)
            {
                label.text = "Waiting for camera";
                image.enabled = false;
            }
            if (hasFrame)
                PreviewInterrupted?.Invoke();
            hasFrame = false;
            yield return reconnectDelay;
        }
    }

    private static async Task<byte[]> GetFrame(CancellationToken token)
    {
        try
        {
            using (var request = new HttpRequestMessage(HttpMethod.Get, PreviewUrl))
            {
                request.Headers.Add("X-Unity-Preview", "1");
                using (HttpResponseMessage response = await Client.SendAsync(request, token).ConfigureAwait(false))
                {
                    if (response.StatusCode == HttpStatusCode.OK)
                        return await response.Content.ReadAsByteArrayAsync().ConfigureAwait(false);
                }
            }
        }
        catch (HttpRequestException)
        {
            // The detector can start later or restart while the battle is open.
        }
        catch (OperationCanceledException)
        {
        }

        return null;
    }
}

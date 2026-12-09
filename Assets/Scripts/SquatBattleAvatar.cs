using System;
using TMPro;
using Unity.InferenceEngine;
using UnityEngine;
using UnityEngine.UI;

public sealed class SquatBattleAvatar : MonoBehaviour
{
    private const int SampleLongSide = 320;
    private const int InputSide = 192;
    private readonly float[] modelInput = new float[3 * InputSide * InputSide];

    private SquatCameraPreview cameraPreview;
    private Image placeholder;
    private TMP_Text actorLabel;
    private RawImage avatar;
    private RawImage shield;
    private Texture2D avatarTexture;
    private Texture2D shieldTexture;
    private SquatForegroundMask mask;
    private Worker worker;
    private Tensor<float> input;
    private Tensor<float> pendingOutput;
    private Vector2 labelHome;
    private float avatarScale;
    private int lastRotation = -1;
    private bool discardPending;
    private bool inferenceFailed;

    public Graphic VisibleGraphic => avatar.enabled ? avatar : placeholder;

    public void Initialize(SquatCameraPreview preview, Image player)
    {
        cameraPreview = preview;
        placeholder = player;
        actorLabel = player.GetComponentInChildren<TMP_Text>();
        if (actorLabel != null)
            labelHome = actorLabel.rectTransform.anchoredPosition;
        var imageObject = new GameObject("Live player", typeof(RectTransform), typeof(RawImage));
        avatar = imageObject.GetComponent<RawImage>();
        avatar.raycastTarget = false;
        RectTransform rect = avatar.rectTransform;
        rect.SetParent(player.transform, false);
        rect.anchorMin = rect.anchorMax = new Vector2(0.5f, 0);
        rect.pivot = new Vector2(0.5f, 0);
        rect.anchoredPosition = Vector2.zero;
        var shieldObject = new GameObject("Guard effect", typeof(RectTransform), typeof(RawImage));
        shield = shieldObject.GetComponent<RawImage>();
        shield.raycastTarget = false;
        shield.rectTransform.SetParent(player.transform, false);
        shield.rectTransform.anchorMin = shield.rectTransform.anchorMax = new Vector2(0.5f, 0);
        shield.rectTransform.pivot = new Vector2(0.5f, 0);
        shield.rectTransform.anchoredPosition = new Vector2(0, -12);
        shield.enabled = false;

        HideAvatar();

        cameraPreview.FrameReady += ProcessFrame;
        cameraPreview.PreviewInterrupted += CameraInterrupted;
    }

    private void OnDestroy()
    {
        if (cameraPreview != null)
        {
            cameraPreview.FrameReady -= ProcessFrame;
            cameraPreview.PreviewInterrupted -= CameraInterrupted;
        }
        if (avatarTexture != null)
            Destroy(avatarTexture);
        if (shieldTexture != null)
            Destroy(shieldTexture);
        input?.Dispose();
        worker?.Dispose();
    }

    public void PausePreview()
    {
        CameraInterrupted();
    }

    public void SetGuard(bool active)
    {
        if (active)
        {
            if (shieldTexture == null)
            {
                const int size = 64;
                var pixels = new Color32[size * size];
                for (int y = 0; y < size; y++)
                {
                    for (int x = 0; x < size; x++)
                    {
                        float radius = new Vector2(x + 0.5f - size / 2f,
                            y + 0.5f - size / 2f).magnitude * 2f / size;
                        float rim = Mathf.Clamp01(1f - Mathf.Abs(radius - 0.90f) * 12f);
                        pixels[x + y * size] = new Color32(65, 224, 255,
                            (byte)Mathf.RoundToInt(radius < 0.99f ? 20f + 210f * rim : 0f));
                    }
                }
                shieldTexture = new Texture2D(size, size, TextureFormat.RGBA32, false);
                shieldTexture.wrapMode = TextureWrapMode.Clamp;
                shieldTexture.SetPixels32(pixels);
                shieldTexture.Apply(false, true);
                shield.texture = shieldTexture;
            }

            Vector2 sizeOfActor = avatar.enabled ? avatar.rectTransform.sizeDelta : placeholder.rectTransform.sizeDelta;
            shield.rectTransform.sizeDelta = sizeOfActor + new Vector2(38, 26);
        }
        shield.enabled = active;
    }

    private void CameraInterrupted()
    {
        discardPending = true;
        avatarScale = 0f;
        HideAvatar();
    }

    private void ProcessFrame(Texture2D frame, int rotation)
    {
        if (inferenceFailed || pendingOutput != null)
            return;

        bool sideways = (rotation & 1) != 0;
        int width = sideways ? frame.height : frame.width;
        int height = sideways ? frame.width : frame.height;
        float scale = (float)SampleLongSide / Mathf.Max(width, height);
        width = Mathf.Max(1, Mathf.RoundToInt(width * scale));
        height = Mathf.Max(1, Mathf.RoundToInt(height * scale));
        if (mask == null || lastRotation != rotation || mask.Width != width || mask.Height != height)
        {
            lastRotation = rotation;
            mask = new SquatForegroundMask(width, height);
            avatarScale = 0f;
        }

        try
        {
            if (worker == null)
            {
                ModelAsset asset = Resources.Load<ModelAsset>("PPHumanSeg/Model");
                if (asset == null)
                    throw new InvalidOperationException("PPHumanSeg model asset is missing.");

                BackendType backend = SystemInfo.supportsComputeShaders ? BackendType.GPUCompute : BackendType.CPU;
                worker = new Worker(ModelLoader.Load(asset), backend);
                input = new Tensor<float>(new TensorShape(1, 3, InputSide, InputSide));
            }

            mask.Sample(frame.GetPixels32(), frame.width, frame.height, rotation);
            mask.WriteModelInput(modelInput, InputSide);
            input.Upload(modelInput);
            worker.Schedule(input);
            pendingOutput = (Tensor<float>)worker.PeekOutput();
            pendingOutput.ReadbackRequest();
            discardPending = false;
        }
        catch (Exception error)
        {
            InferenceError(error);
        }
    }

    private void Update()
    {
        if (pendingOutput == null)
            return;

        try
        {
            if (!pendingOutput.IsReadbackRequestDone())
                return;

            using Tensor<float> result = pendingOutput.ReadbackAndClone();
            pendingOutput = null;
            if (discardPending)
                return;

            if (mask.TryExtract(result.DownloadToArray(), InputSide, out RectInt bounds))
                ShowAvatar(bounds, mask.Width, mask.Height);
            else
                HideAvatar();
        }
        catch (Exception error)
        {
            InferenceError(error);
        }
    }

    private void InferenceError(Exception error)
    {
        pendingOutput = null;
        inferenceFailed = true;
        HideAvatar();
        Debug.LogWarning($"Player cutout unavailable: {error.Message}");
    }

    private void ShowAvatar(RectInt bounds, int width, int height)
    {
        if (avatarTexture == null || avatarTexture.width != width || avatarTexture.height != height)
        {
            if (avatarTexture != null)
                Destroy(avatarTexture);
            avatarTexture = new Texture2D(width, height, TextureFormat.RGBA32, false)
            {
                filterMode = FilterMode.Bilinear,
                wrapMode = TextureWrapMode.Clamp,
            };
            avatar.texture = avatarTexture;
        }
        avatarTexture.SetPixels32(mask.Pixels);
        avatarTexture.Apply(false);

        if (avatarScale <= 0f)
            avatarScale = Mathf.Min(178f / bounds.height, 175f / bounds.width);
        float scale = Mathf.Min(avatarScale, 194f / bounds.height, 195f / bounds.width);
        avatar.uvRect = new Rect((float)bounds.x / width, (float)bounds.y / height,
            (float)bounds.width / width, (float)bounds.height / height);
        avatar.rectTransform.sizeDelta = new Vector2(bounds.width * scale, bounds.height * scale);
        avatar.enabled = true;
        placeholder.enabled = false;
        if (actorLabel != null)
        {
            actorLabel.text = "Player";
            actorLabel.rectTransform.anchoredPosition = new Vector2(0, avatar.rectTransform.sizeDelta.y - 27f);
        }
    }

    private void HideAvatar()
    {
        avatar.enabled = false;
        placeholder.enabled = true;
        if (actorLabel != null)
        {
            actorLabel.text = "Player";
            actorLabel.rectTransform.anchoredPosition = labelHome;
        }
    }
}

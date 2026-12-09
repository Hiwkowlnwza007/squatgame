using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

public class LobbyMenu : MonoBehaviour
{
    [SerializeField] private GameObject gameTutorialPanel;
    private SquatHandPointer handPointer;
    private UdpClient listener;
    private IPEndPoint sender = new IPEndPoint(IPAddress.Any, 0);
    private float lastDetectorPacket = float.NegativeInfinity;
    private string detectorState;
    private GameObject difficultyPanel;

    [Serializable]
    private sealed class HandPacket
    {
        public string type;
        public bool active;
        public float x;
        public float y;
        public string state;
        public string name;
        public string message;
        public float progress;
    }

    private void Start()
    {
        Canvas canvas = gameTutorialPanel.GetComponentInParent<Canvas>(true);
        TMP_Text guide = gameTutorialPanel.GetComponentInChildren<TMP_Text>(true);
        foreach (TMP_Text label in gameTutorialPanel.GetComponentsInChildren<TMP_Text>(true))
        {
            if (label.text.Length > guide.text.Length)
                guide = label;
        }
        CreateDifficultyMenu(canvas.transform, guide.font);
        SquatCameraControl.AddTo(canvas.transform, guide.font);
        handPointer = SquatHandPointer.Create(canvas, guide.font);
        handPointer.SetMenuOpen(true);
        handPointer.SetHint("รอกล้อง · กดเปิดกล้อง");
        try
        {
            listener = new UdpClient(new IPEndPoint(IPAddress.Loopback, 5005));
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not listen for lobby hand controls: {exception.Message}");
        }
    }

    private void Update()
    {
        if (listener == null)
            return;

        try
        {
            for (int i = 0; i < 32 && listener.Available > 0; i++)
            {
                string json = Encoding.UTF8.GetString(listener.Receive(ref sender));
                try
                {
                    HandPacket packet = JsonUtility.FromJson<HandPacket>(json);
                    if (!string.IsNullOrEmpty(packet?.type))
                        HandleDetectorPacket(packet);
                }
                catch (ArgumentException)
                {
                    // Ignore an invalid detector packet.
                }
            }
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not receive lobby hand controls: {exception.Message}");
        }

        if (!handPointer.HasRecentPackets)
            handPointer.PauseForMenu();

        if (!handPointer.IsSuspended && Time.unscaledTime - lastDetectorPacket > 4f)
        {
            detectorState = null;
            handPointer.SetHint("รอกล้อง · กดเปิดกล้อง");
        }
    }

    private void HandleDetectorPacket(HandPacket packet)
    {
        lastDetectorPacket = Time.unscaledTime;
        handPointer.ReceiveDetectorSignal(packet.type, packet.state, packet.name);
        if (packet.type == "pointer")
        {
            handPointer.Receive(packet.active, packet.x, packet.y);
            return;
        }

        if (packet.type == "calib_status")
        {
            detectorState = "CALIBRATE";
            int percent = Mathf.RoundToInt(Mathf.Clamp01(packet.progress) * 100);
            handPointer.SetHint($"คาลิเบรต {percent}%\n{packet.message}");
            return;
        }

        if ((packet.type == "state" || packet.type == "command_ignored") &&
            !string.IsNullOrEmpty(packet.state) && packet.state != detectorState)
        {
            detectorState = packet.state;
            if (detectorState == "PREP" || detectorState == "CALIBRATE")
                handPointer.SetHint("ยืนให้กล้องเห็นทั้งตัว หันเฉียง 30–45° แล้วรอคาลิเบรต");
            else if (detectorState == "LOST")
                handPointer.SetHint("ถอยให้กล้องเห็นทั้งตัว");
            else if (detectorState == "PLAY" || detectorState == "PAUSED")
                handPointer.SetHint(null);
        }
    }

    private void OnDisable()
    {
        listener?.Dispose();
        listener = null;
    }

    public void StartGame()
    {
        difficultyPanel.SetActive(true);
    }

    private void CreateDifficultyMenu(Transform parent, TMP_FontAsset font)
    {
        difficultyPanel = new GameObject("Difficulty Menu", typeof(RectTransform), typeof(Image));
        difficultyPanel.transform.SetParent(parent, false);
        var overlay = (RectTransform)difficultyPanel.transform;
        overlay.anchorMin = Vector2.zero;
        overlay.anchorMax = Vector2.one;
        overlay.offsetMin = overlay.offsetMax = Vector2.zero;
        difficultyPanel.GetComponent<Image>().color = new Color32(13, 21, 36, 250);

        TMP_Text title = CreateDifficultyLabel(difficultyPanel.transform, font, "เลือกระดับความยาก");
        PlaceDifficultyItem(title.rectTransform, 165, new Vector2(550, 52));
        title.fontSize = 34;

        AddDifficultyButton(font, "ง่าย · ทำถูก 4 จาก 10 ครั้ง", 84, () => StartBattle(4));
        AddDifficultyButton(font, "ปกติ · ทำถูก 6 จาก 10 ครั้ง", 16, () => StartBattle(6));
        AddDifficultyButton(font, "ยาก · ทำถูก 8 จาก 10 ครั้ง", -52, () => StartBattle(8));
        AddDifficultyButton(font, "กลับ", -144, () => difficultyPanel.SetActive(false));
        difficultyPanel.SetActive(false);
    }

    private void AddDifficultyButton(TMP_FontAsset font, string label, float y,
        UnityEngine.Events.UnityAction click)
    {
        var item = new GameObject(label, typeof(RectTransform), typeof(Image), typeof(Button));
        item.transform.SetParent(difficultyPanel.transform, false);
        PlaceDifficultyItem((RectTransform)item.transform, y, new Vector2(360, 54));
        Image background = item.GetComponent<Image>();
        background.color = new Color32(43, 65, 94, 255);
        Button button = item.GetComponent<Button>();
        button.targetGraphic = background;
        button.onClick.AddListener(click);

        TMP_Text caption = CreateDifficultyLabel(item.transform, font, label);
        caption.rectTransform.anchorMin = Vector2.zero;
        caption.rectTransform.anchorMax = Vector2.one;
        caption.rectTransform.offsetMin = caption.rectTransform.offsetMax = Vector2.zero;
        caption.fontSize = 24;
    }

    private static TMP_Text CreateDifficultyLabel(Transform parent, TMP_FontAsset font, string message)
    {
        var item = new GameObject("Label", typeof(RectTransform), typeof(TextMeshProUGUI));
        item.transform.SetParent(parent, false);
        var label = item.GetComponent<TextMeshProUGUI>();
        label.font = font;
        label.alignment = TextAlignmentOptions.Center;
        label.raycastTarget = false;
        label.text = message;
        return label;
    }

    private static void PlaceDifficultyItem(RectTransform rect, float y, Vector2 size)
    {
        rect.anchorMin = rect.anchorMax = new Vector2(0.5f, 0.5f);
        rect.anchoredPosition = new Vector2(0, y);
        rect.sizeDelta = size;
    }

    private static void StartBattle(int correctRepsToWin)
    {
        BattleController.NextCorrectRepsToWin = correctRepsToWin;
        SceneManager.LoadScene("Battle");
    }

    public void OpenTutorial()
    {
        gameTutorialPanel.SetActive(true);
    }

    public void CloseTutorial()
    {
        gameTutorialPanel.SetActive(false);
    }

    public void OpenSquatPractice()
    {
        SceneManager.LoadScene("SquatPractice");
    }
}

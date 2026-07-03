using UnityEngine;

/// <summary>
/// Draws a small binary frame-counter marker in the top-left of the Game view
/// so an external screen capture can decode exactly which game frame each
/// captured image shows.
///
/// You do NOT need to add this component to a scene: it spawns itself
/// automatically when play starts and survives scene loads
/// (DontDestroyOnLoad), so the marker is present in every scene. Enable it and
/// tweak its size/position under Edit > Preferences > Analysis (see
/// Editor/AnalysisPreferences.cs).
///
/// Layout (left to right, drawn as solid squares):
///   [RED][GREEN][BLUE]  = finder anchor (locates the marker + its scale)
///   [b0][b1]...[b23]    = 24 data squares, white = 1 / black = 0, LSB first,
///                         encoding Time.frameCount
///
/// It also draws a bottom-right corner mark [BLUE][GREEN][RED] (reversed, so it
/// is distinct from the top-left anchor) whose red square's bottom-right pixel
/// is the Game view's bottom-right corner. Together with the top-left anchor
/// this lets the capture app auto-detect the Game-view rectangle ("find
/// region"), so you can capture just the game instead of the whole monitor.
///
/// The analyzer (gameframe.py) finds the RGB anchor, measures the square size
/// from it, and reads the 24 data squares - so exact placement/scale do not
/// need to match, only the BITS count below.
/// </summary>
[DefaultExecutionOrder(32000)]
public class FrameMarker : MonoBehaviour
{
    // Number of data squares. MUST match BITS in gameframe.py. 24 -> ~16.7M frames.
    public const int Bits = 24;

    // Preference keys, shared with the editor Preferences/Analysis pane.
    public const string PrefEnabled = "Analysis.FrameMarker.Enabled";
    public const string PrefSquare = "Analysis.FrameMarker.SquareSize";
    public const string PrefOriginX = "Analysis.FrameMarker.OriginX";
    public const string PrefOriginY = "Analysis.FrameMarker.OriginY";

    public static FrameMarker Instance { get; private set; }

    static Texture2D _white, _black, _red, _green, _blue;

    // Config is stored in EditorPrefs so it is driven by the Preferences pane.
    // In a player build there are no EditorPrefs: only show in development
    // builds so the marker can never leak into a release.
    public static bool ConfigEnabled
    {
        get
        {
#if UNITY_EDITOR
            return UnityEditor.EditorPrefs.GetBool(PrefEnabled, true);
#else
            return Debug.isDebugBuild;
#endif
        }
    }

    public static int ConfigSquare
    {
        get
        {
#if UNITY_EDITOR
            return Mathf.Max(4, UnityEditor.EditorPrefs.GetInt(PrefSquare, 24));
#else
            return 24;
#endif
        }
    }

    public static int ConfigOriginX
    {
        get
        {
#if UNITY_EDITOR
            return Mathf.Max(0, UnityEditor.EditorPrefs.GetInt(PrefOriginX, 0));
#else
            return 0;
#endif
        }
    }

    public static int ConfigOriginY
    {
        get
        {
#if UNITY_EDITOR
            return Mathf.Max(0, UnityEditor.EditorPrefs.GetInt(PrefOriginY, 0));
#else
            return 0;
#endif
        }
    }

    /// <summary>Auto-spawn the persistent marker when play starts.</summary>
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Bootstrap()
    {
        if (!ConfigEnabled || Instance != null)
            return;
        var go = new GameObject("FrameMarker (auto)");
        DontDestroyOnLoad(go);
        go.AddComponent<FrameMarker>();
    }

    /// <summary>Spawn or despawn the marker to match the current preference.
    /// Called by the Preferences pane so toggling takes effect during play.</summary>
    public static void ApplyConfig()
    {
        if (ConfigEnabled)
            Bootstrap();
        else if (Instance != null)
            Destroy(Instance.gameObject);
    }

    void Awake()
    {
        if (Instance != null && Instance != this)
        {
            Destroy(gameObject);
            return;
        }
        Instance = this;
        DontDestroyOnLoad(gameObject);
    }

    void OnDestroy()
    {
        if (Instance == this)
            Instance = null;
    }

    void OnGUI()
    {
        if (Event.current.type != EventType.Repaint || !ConfigEnabled)
            return;

        EnsureTextures();

        // Time.frameCount is unique and monotonic per rendered frame.
        long frame = Time.frameCount;
        int s = ConfigSquare;
        int x = ConfigOriginX;
        int y = ConfigOriginY;

        Color prev = GUI.color;
        GUI.color = Color.white; // DrawTexture tints by GUI.color; keep it neutral

        Blit(ref x, y, s, _red);
        Blit(ref x, y, s, _green);
        Blit(ref x, y, s, _blue);

        for (int i = 0; i < Bits; i++)
            Blit(ref x, y, s, ((frame >> i) & 1L) == 1L ? _white : _black);

        // Bottom-right corner registration mark (reversed order: blue, green,
        // red) so the capture app can auto-find the Game-view rectangle. The
        // red square's bottom-right pixel is the Game view's bottom-right
        // corner; the top-left corner comes from the anchor above. Reversed
        // order keeps it distinct from the top-left RGB anchor.
        if (Screen.width > 6 * s && Screen.height > 2 * s)
        {
            int bx = Screen.width - 3 * s;
            int by = Screen.height - s;
            Blit(ref bx, by, s, _blue);
            Blit(ref bx, by, s, _green);
            Blit(ref bx, by, s, _red);
        }

        GUI.color = prev;
    }

    static void Blit(ref int x, int y, int s, Texture2D tex)
    {
        GUI.DrawTexture(new Rect(x, y, s, s), tex);
        x += s;
    }

    static void EnsureTextures()
    {
        if (_white != null)
            return;
        _white = Solid(Color.white);
        _black = Solid(Color.black);
        _red = Solid(Color.red);
        _green = Solid(Color.green);
        _blue = Solid(Color.blue);
    }

    static Texture2D Solid(Color c)
    {
        var t = new Texture2D(1, 1, TextureFormat.RGBA32, false);
        t.SetPixel(0, 0, c);
        t.filterMode = FilterMode.Point;
        t.wrapMode = TextureWrapMode.Clamp;
        t.Apply();
        return t;
    }
}

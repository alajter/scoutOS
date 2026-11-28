"""Player positional heatmaps from Sofascore -> PNG on a pitch."""
import os, numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Circle, Arc
from scoutos import net

def _get(u):
    d = net.get(u, ttl=7*86400)
    return d if d is not None else net.browser_get(u)

def points(pid, ut=325, se=87678):
    hm = _get(f"https://api.sofascore.com/api/v1/player/{pid}/unique-tournament/{ut}/season/{se}/heatmap/overall")
    return (hm or {}).get("points", [])

def _pitch(ax):
    ax.add_patch(Rectangle((0,0),100,100,fill=False,color="white",lw=2))
    ax.plot([50,50],[0,100],color="white",lw=1.5)
    ax.add_patch(Circle((50,50),9,fill=False,color="white",lw=1.5))
    for x0 in (0,83.5):
        ax.add_patch(Rectangle((x0,21.1),16.5,57.8,fill=False,color="white",lw=1.5))
    ax.set_xlim(-2,102); ax.set_ylim(-2,102); ax.axis("off")

def render(pid, name, ut=325, se=87678, out="data/heatmaps"):
    pts = points(pid, ut, se)
    if not pts: return None
    grid = np.zeros((50,50))
    for p in pts:
        gx=min(49,int(p["x"]/100*50)); gy=min(49,int(p["y"]/100*50))
        grid[gy,gx]+=p.get("count",1)
    # smooth
    from numpy import exp
    k=np.array([exp(-((i-3)**2)/4.0) for i in range(7)]); k/=k.sum()
    for _ in range(2):
        grid=np.apply_along_axis(lambda m:np.convolve(m,k,mode="same"),0,grid)
        grid=np.apply_along_axis(lambda m:np.convolve(m,k,mode="same"),1,grid)
    fig,ax=plt.subplots(figsize=(7,4.6)); ax.set_facecolor("#1b7a3d"); fig.patch.set_facecolor("#1b7a3d")
    ax.imshow(grid,extent=[0,100,0,100],origin="lower",cmap="hot",alpha=0.85,aspect="auto",interpolation="bilinear")
    _pitch(ax)
    ax.set_title(f"{name}  —  mapa de calor (ataca →)",color="white",fontsize=12)
    os.makedirs(out,exist_ok=True)
    safe="".join(c if c.isalnum() else "_" for c in name)
    path=f"{out}/{safe}.png"; fig.savefig(path,dpi=110,bbox_inches="tight",facecolor=fig.get_facecolor()); plt.close(fig)
    return path

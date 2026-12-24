/* Controlled GTK automation for VESTA Utilities -> 2D Data Display.
 * No structure/density calculations are replaced; VESTA draws the data. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
typedef struct List {void *data;struct List *next,*prev;} List;
static int started,ticks;
static void *chosen,*slice,*ok,*raster,*spin,*fit,*zoomout,*entries[128];
static int entry_count,want_percent;
static void *percent_entry;
static void *fn(const char*n){return dlsym(RTLD_DEFAULT,n);}
static const char *type(void*w){const char*(*f)(void*)=fn("g_type_name_from_instance");return f?f(w):"?";}
static void scan(void*w,void*depth){
 int d=(int)(long)depth;
 const char*t=type(w),*label=NULL;
 if(strstr(t,"Button")){char*(*tip)(void*)=fn("gtk_widget_get_tooltip_text");char*q=tip?tip(w):NULL;
  if(q){if(!strcmp(q,"Fit to the screen"))fit=w;if(!strcmp(q,"Zoom out"))zoomout=w;fprintf(stderr,"TOOLTIP %p %s %s\n",w,t,q);void(*release)(void*)=fn("g_free");release(q);}
 }

 if(strstr(t,"Label")){const char*(*f)(void*)=fn("gtk_label_get_text");if(f)label=f(w);}
 if(strstr(t,"MenuItem")){const char*(*f)(void*)=fn("gtk_menu_item_get_label");if(f)label=f(w);}
 if(!strcmp(t,"GtkButton")||!strcmp(t,"GtkCheckButton")||!strcmp(t,"GtkRadioButton")){const char*(*f)(void*)=fn("gtk_button_get_label");if(f)label=f(w);}
 if(strstr(t,"Entry")){const char*(*f)(void*)=fn("gtk_entry_get_text");if(f)label=f(w);}
 if(strstr(t,"Window")||strstr(t,"Dialog")){const char*(*f)(void*)=fn("gtk_window_get_title");if(f)label=f(w);}
 if(!strcmp(t,"wxPizza")){int(*ww)(void*)=fn("gtk_widget_get_allocated_width");int(*hh)(void*)=fn("gtk_widget_get_allocated_height");fprintf(stderr,"PIZZA %p %dx%d depth=%d\n",w,ww(w),hh(w),d);}
 if(label&&strstr(label,"Step")&&strchr(label,'%'))want_percent=1;
 if(want_percent&&!strcmp(t,"GtkEntry")){percent_entry=w;want_percent=0;}
 if(!strcmp(t,"GtkSpinButton"))spin=w;
 if(!strcmp(t,"GtkEntry")&&entry_count<128)entries[entry_count++]=w;
 if(label&&!strcmp(t,"GtkButton")&&!strcmp(label,"gtk-ok"))ok=w;
 if(label&&strstr(t,"MenuItem")&&strstr(label,"Raster Image"))raster=w;
 if(getenv("VESTA_2D_DEBUG"))fprintf(stderr,"TREE %d %p %s %s\n",d,w,t,label?label:"");
 if(label&&!strcmp(t,"GtkButton")&&!strcmp(label,"Slice..."))slice=w;
 if(label&&strstr(t,"MenuItem")&&strstr(label,"2D Data"))chosen=w;
 if(strstr(t,"MenuItem")){void*(*f)(void*)=fn("gtk_menu_item_get_submenu");void*sub=f?f(w):NULL;if(sub)scan(sub,(void*)(long)(d+1));}
 unsigned long(*ct)(void)=fn("gtk_container_get_type");int(*isa)(void*,unsigned long)=fn("g_type_check_instance_is_a");
 void(*each)(void*,void(*)(void*,void*),void*)=fn("gtk_container_foreach");
 if(ct&&isa&&each&&isa(w,ct()))each(w,scan,(void*)(long)(d+1));
}
static int saved_check(void*unused){
 const char*out=getenv("VESTA_2D_OUTPUT");struct stat st;
 if(out&&!stat(out,&st)&&st.st_size>0){fprintf(stderr,"VESTA_2D_SAVED %s %ld\n",out,(long)st.st_size);fflush(stderr);_exit(0);}
 fprintf(stderr,"VESTA_2D_ERROR no saved output\n");fflush(stderr);_exit(2);
}
static int resolution_dump(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"RESOLUTION DUMP\n");for(List*p=l;p;p=p->next){const char*(*title)(void*)=fn("gtk_window_get_title");const char*t=title(p->data);
 if(t&&!strcmp(t,"Export image")){
  spin=NULL;ok=NULL;scan(p->data,0);
  if(spin&&ok){void(*value)(void*,double)=fn("gtk_spin_button_set_value");const char*scale=getenv("VESTA_2D_SCALE");value(spin,scale?atof(scale):8.0);
   unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(3000,saved_check,NULL);void(*click)(void*)=fn("gtk_button_clicked");click(ok);break;
  }
 }}if(free_list)free_list(l);return 0;
}
static int export_dump(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"EXPORT DUMP\n");for(List*p=l;p;p=p->next){
  const char*(*title)(void*)=fn("gtk_window_get_title");int(*visible)(void*)=fn("gtk_widget_get_visible");const char*t=title(p->data);
  if(t&&!strcmp(t,"Export Raster Image")&&visible(p->data)&&!strcmp(type(p->data),"GtkFileChooserDialog")){
   scan(p->data,0);
   const char*out=getenv("VESTA_2D_OUTPUT");if(!out)return 0;char dir[4096];snprintf(dir,sizeof(dir),"%s",out);char*slash=strrchr(dir,'/');if(!slash)return 0;*slash=0;
   int(*folder)(void*,const char*)=fn("gtk_file_chooser_set_current_folder");void(*name)(void*,const char*)=fn("gtk_file_chooser_set_current_name");
   folder(p->data,dir);name(p->data,slash+1);
   List*(*filters)(void*)=fn("gtk_file_chooser_list_filters");const char*(*filtername)(void*)=fn("gtk_file_filter_get_name");void(*setfilter)(void*,void*)=fn("gtk_file_chooser_set_filter");
   List*fs=filters(p->data);for(List*q=fs;q;q=q->next){const char*n=filtername(q->data);fprintf(stderr,"FILTER %s\n",n?n:"");if(n&&(strstr(n,"PNG")||strstr(n,"png")))setfilter(p->data,q->data);}
   void(*free_slist)(void*)=fn("g_slist_free");free_slist(fs);
   unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,resolution_dump,NULL);void(*response)(void*,int)=fn("gtk_dialog_response");response(p->data,-3);break;
  }
 }if(free_list)free_list(l);return 0;
}
static int after_fit(void*unused){
 if(raster){unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,export_dump,NULL);void(*activate)(void*)=fn("gtk_menu_item_activate");activate(raster);}return 0;
}
static int export_menu(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 for(List*p=l;p;p=p->next){const char*(*title)(void*)=fn("gtk_window_get_title");const char*t=title(p->data);if(t&&strstr(t,"2D Data Display")){
  int ww=0,hh=0;void(*get_size)(void*,int*,int*)=fn("gtk_window_get_size");get_size(p->data,&ww,&hh);fprintf(stderr,"VESTA_2D_ACTUAL_WINDOW %dx%d\n",ww,hh);fit=NULL;zoomout=NULL;percent_entry=NULL;want_percent=0;scan(p->data,0);
 }}if(free_list)free_list(l);
 if(fit){fprintf(stderr,"VESTA_2D_FIT\n");void(*emit)(void*,const char*,...)=fn("g_signal_emit_by_name");emit(fit,"clicked");if(zoomout){
 if(!percent_entry){fprintf(stderr,"VESTA_2D_ERROR missing zoom percentage control\n");return 0;}
 const char*percent=getenv("VESTA_2D_ZOOM_OUT_PERCENT");void(*set)(void*,const char*)=fn("gtk_entry_set_text");set(percent_entry,percent?percent:"19");emit(percent_entry,"activate");void(*focus)(void*)=fn("gtk_widget_grab_focus");focus(zoomout);
 const char*steps=getenv("VESTA_2D_ZOOM_OUT_STEPS");int count=steps?atoi(steps):2;for(int step=0;step<count;step++)emit(zoomout,"clicked");fprintf(stderr,"VESTA_2D_LAYOUT_ZOOM_OUT %d\n",count);}}
 unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,after_fit,NULL);return 0;
}
static int dump3(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"SLICE DUMP\n");for(List*p=l;p;p=p->next){const char*(*title)(void*)=fn("gtk_window_get_title");const char*t=title(p->data);if(t&&!strcmp(t,"Create New Slice")){
  entry_count=0;ok=NULL;scan(p->data,0);
  void(*set)(void*,const char*)=fn("gtk_entry_set_text");
  if(entry_count==23&&ok){const char*distance=getenv("VESTA_2D_DISTANCE");const char*fraction=getenv("VESTA_2D_FRACTION");
   if(!distance||!fraction){fprintf(stderr,"VESTA_2D_ERROR missing plane parameters\n");return 0;}
   set(entries[1],"0");set(entries[2],"0");set(entries[3],"1");
   set(entries[4],distance);set(entries[5],fraction);set(entries[13],"0");set(entries[16],fraction);
   fprintf(stderr,"VESTA_2D_PLANE 0 0 1 distance=%s fraction=%s\n",distance,fraction);
   unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(3000,export_menu,NULL);void(*click)(void*)=fn("gtk_button_clicked");click(ok);
  }else fprintf(stderr,"Unexpected slice controls %d\n",entry_count);
 }}if(free_list)free_list(l);return 0;
}
static int dump2(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"DIALOG DUMP\n");for(List*p=l;p;p=p->next)scan(p->data,0);if(free_list)free_list(l);if(slice){
 List*ws=tops?tops():NULL;for(List*p=ws;p;p=p->next){const char*(*title)(void*)=fn("gtk_window_get_title");const char*t=title(p->data);
  if(t&&strstr(t,"2D Data Display")){void(*resize)(void*,int,int)=fn("gtk_window_resize");
   const char*w=getenv("VESTA_2D_WINDOW_WIDTH");const char*h=getenv("VESTA_2D_WINDOW_HEIGHT");
   void(*resizable)(void*,int)=fn("gtk_window_set_resizable");resizable(p->data,1);
   void(*hints)(void*,void*,void*,int)=fn("gtk_window_set_geometry_hints");hints(p->data,NULL,NULL,0);
   resize(p->data,w?atoi(w):1800,h?atoi(h):1000);
   void*(*get_window)(void*)=fn("gtk_widget_get_window");void*gwin=get_window(p->data);
   void(*gresize)(void*,int,int)=fn("gdk_window_resize");if(gwin)gresize(gwin,w?atoi(w):1800,h?atoi(h):1000);
   typedef struct {int x,y,width,height;} Allocation;
   Allocation allocation={0,0,w?atoi(w):1800,h?atoi(h):1000};
   void(*allocate)(void*,void*)=fn("gtk_widget_size_allocate");allocate(p->data,&allocation);
   /* Deliver the configure event to wxGTK as well as resizing its GDK window. */
   typedef struct {int type;void*window;char send_event;int x,y,width,height;} Configure;
   void*(*new_event)(int)=fn("gdk_event_new");int(*widget_event)(void*,void*)=fn("gtk_widget_event");
   void*(*ref)(void*)=fn("g_object_ref");void(*free_event)(void*)=fn("gdk_event_free");
   Configure*event=new_event(13);event->window=ref(gwin);event->send_event=1;event->x=0;event->y=0;event->width=w?atoi(w):1800;event->height=h?atoi(h):1000;
   widget_event(p->data,event);free_event(event);
   fprintf(stderr,"VESTA_2D_LAYOUT window=%sx%s equal-height colorbar and spaced slice\n",w?w:"1800",h?h:"1000");
  }
 }if(free_list)free_list(ws);
 unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,dump3,NULL);void(*click)(void*)=fn("gtk_button_clicked");click(slice);}return 0;
}
static int timer(void*unused){
 ticks++;
 if(ticks!=3&&ticks!=6)return ticks<7;
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"TICK %d\n",ticks);for(List*p=l;p;p=p->next)scan(p->data,0);if(free_list)free_list(l);
 if(ticks==3&&chosen){fprintf(stderr,"ACTIVATE 2D\n");unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,dump2,NULL);void(*activate)(void*)=fn("gtk_menu_item_activate");activate(chosen);}
 return ticks<7;
}
void gtk_widget_show(void*w){
 void(*real)(void*)=dlsym(RTLD_NEXT,"gtk_widget_show");real(w);
 if(!started){started=1;unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");if(add)add(1000,timer,NULL);}
}
